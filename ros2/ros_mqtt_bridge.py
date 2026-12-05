#!/usr/bin/env python3
"""
Pont ROS 2 (Humble) <-> MQTT pour le Command Post.

  ROS 2 -> MQTT -> backend -> WebSocket -> dashboard
    /ona/parsed_targets (String JSON) -> targets/<id>
    /ona/beacons        (String JSON) -> beacons/<id>   (+ events/<id> a la 1re detection)
    /odom, /battery_state, sante      -> robots/writer     (2 Hz)
    /executor/odom, /executor/status  -> robots/executor   (2 Hz) + missions/<id>
    /diagnostics + silence topics     -> events/<id>       (sur changement)

  Dashboard -> backend -> MQTT -> ROS 2
    cmd/assign-plan     -> /executor/mission  (plan ordonne : une etape apres l'autre)
    cmd/assign-mission  -> /executor/mission  (l'Executor se deplace jusqu'a la balise)
    cmd/cancel-mission  -> /executor/mission  {"cancel": true}

  Simulation de l'equipe (living_map_ws, Gazebo) - phase 2 :
    /ona/parsed_targets (JSON agrege de ona_gateway) -> targets/<type>-<writer>-<seq> + ona/trails + ona/site
    /<robot>/odom (writer1, writer2, executor...)    -> robots/<robot>   (seulement au contact d'un relais)
    /<robot>/scan (LiDAR)                            -> ona/map  : carte construite avec les scans rapatries
    /ona/mission_proposal (briefing propose par l'ONA) -> garde ; le poste valide -> /ona/mission (latched)
    Robots suivis : variable ROBOTS (def. writer1,writer2,executor).

  Zero radio dans la zone (regle du challenge) : un Writer ne parle a l'ONA que pres d'un Strong Node
  (STRONG_NODES, rayon 1 m comme writer_rta) ; l'Executor seulement a l'entree. Entre deux relais, ses
  scans LiDAR restent a bord et arrivent d'un coup au relais suivant : la carte se remplit par morceaux.
  LIVE_TELEMETRY=1 : positions et scans en direct (debogage uniquement, hors regle du challenge).

Securite (phase 2) :
  - connexion MQTT en TLS mutuel (certificat client ona_bridge + mot de passe), voir scripts/setup.py ;
  - chaque message publie est signe (Ed25519, cle privee de l'ONA) ;
  - une commande n'est executee que si elle est signee par le poste de commandement ;
  - battement de coeur signe sur ona/heartbeat (1 Hz) : le poste detecte la perte du lien.

Variables d'environnement (sinon valeurs du fichier .env genere par scripts/setup.py) :
  MQTT_HOST   MQTT_PORT   ROBOT_ID (def. writer)
  ANCHOR_LAT / ANCHOR_LON (def. Tunis, comme le dashboard)

Lancer :  source /opt/ros/humble/setup.bash && python3 ros_mqtt_bridge.py
"""
import json
import os
import queue
import sys
import time
from pathlib import Path

import rclpy
from diagnostic_msgs.msg import DiagnosticArray
from nav_msgs.msg import Odometry
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy, qos_profile_sensor_data
from sensor_msgs.msg import BatteryState, LaserScan
from std_msgs.msg import String

import bridge_core as core
import livmap_core as lm
import zone

# pycommon (securite) : a cote de ce fichier dans le conteneur (/app), ou a la racine du depot
for _root in (Path(__file__).resolve().parent, Path(__file__).resolve().parent.parent):
    if (_root / 'pycommon').is_dir():
        sys.path.insert(0, str(_root))
        break
from pycommon.env import connect, load_env, make_client, resolve  # noqa: E402
from pycommon.signing import SignatureError, Verifier, load_private, load_public, sign  # noqa: E402


def guarded(fn):
    """Une exception dans un callback est loguee mais ne tue pas le pont."""
    def wrapper(self, *a, **k):
        try:
            return fn(self, *a, **k)
        except Exception as e:  # noqa: BLE001
            self.get_logger().error(f'{fn.__name__}: {type(e).__name__}: {e}')
    wrapper.__name__ = fn.__name__
    return wrapper


KEEPALIVE_S = 3.0      # republie cibles/robots (ts d'origine) : backend et late joiners convergent
BEACON_KEEPALIVE_S = 5.0
TARGET_TTL_S = 180.0   # on arrete de republier une cible apres 3 min sans nouvelle
MAP_PERIOD_S = 2.0     # carte LiDAR envoyee au plus toutes les 2 s (seulement si elle a change)
SCAN_PERIOD_S = 0.4    # un scan integre toutes les 0,4 s par robot (largement assez a 0,35 m/s)
LIDAR_DX = float(os.environ.get('LIDAR_DX', '-0.03'))   # LiDAR 3 cm derriere le centre (writer_v1.urdf)


class MqttOut:
    """Client MQTT securise : TLS mutuel, messages signes, commandes verifiees, file des commandes recues."""

    def __init__(self, host, port, log):
        self.log = log
        self.connected = False
        self.commands = queue.SimpleQueue()   # (topic, texte) -> traite dans le thread ROS
        self.rejected = 0
        env = load_env()
        env['MQTT_HOST'], env['MQTT_PORT'] = host or env.get('MQTT_HOST', 'localhost'), str(port or env.get('MQTT_PORT', 8883))
        self.key = load_private(resolve(env['ONA_SIGNING_KEY']))
        self.verifier = Verifier({'cp': load_public(resolve(env['CP_VERIFY_KEY']))})
        self.c = make_client(env, 'MQTT_ONA', 'ona-bridge')
        self.c.on_connect = self._on_connect
        self.c.on_disconnect = self._on_disconnect
        self.c.on_message = self._on_message
        connect(self.c, env)
        log.info(f"MQTT securise vers {env['MQTT_HOST']}:{env['MQTT_PORT']} (TLS mutuel + signatures Ed25519)")

    def _on_connect(self, client, userdata, flags, rc, props=None):
        self.connected = not rc.is_failure
        self.c.subscribe('cmd/#', qos=1)
        self.log.info(f'MQTT connecte ({rc}), abonne a cmd/#')

    def _on_disconnect(self, *args):
        self.connected = False
        self.log.warn('MQTT deconnecte (reconnexion auto, messages QoS 1 gardes)')

    def _on_message(self, client, userdata, msg):
        try:
            cmd = self.verifier.verify(msg.payload)
        except SignatureError as e:
            self.rejected += 1
            self.log.error(f'COMMANDE REJETEE sur {msg.topic} ({e}) : non transmise aux robots')
            return
        try:
            self.commands.put((msg.topic, json.dumps(cmd)))
        except Exception:  # noqa: BLE001
            pass

    def publish(self, topic, payload, qos=1):
        self.c.publish(topic, sign(self.key, 'ona', payload), qos=qos)


class RosMqttBridge(Node):
    def __init__(self):
        super().__init__('ros_mqtt_bridge')
        host = os.environ.get('MQTT_HOST')          # sinon : valeur du .env
        port = os.environ.get('MQTT_PORT')
        self.robot_id = os.environ.get('ROBOT_ID', 'writer')
        self.out = MqttOut(host, port, self.get_logger())
        self.get_logger().info(f'Pont ROS2<->MQTT vers {host}:{port} (robot={self.robot_id})')

        # --- Writer ---
        self.health = core.HealthTracker()
        self.pos = (0.0, 0.0)
        self.theta = 0.0
        self.odom_t = None
        self.batt_pct = None
        # --- Executor / missions / balises ---
        self.exec_pos = None
        self.exec_theta = 0.0
        self.exec_t = None
        self.exec_status = {}
        self.missions = core.MissionTracker(start=int(time.time()) % 1000 * 10 + 1)
        self.last_mission_pub = 0.0
        self.beacons = {}   # id -> {'payload', 'last_pub'}
        self.dispatch = core.AutoDispatcher(enabled=os.environ.get('AUTO_DISPATCH', '1') != '0')
        self.targets = {}   # topic -> [payload, derniere publication, derniere reception]
        self.n_targets_in = 0

        # --- Simulation de l'equipe (living_map_ws) : plusieurs robots, carte LiDAR ---
        self.robot_names = [n for n in (x.strip() for x in os.environ.get('ROBOTS', 'writer1,writer2,executor').split(','))
                            if n and n.replace('_', '').isalnum()]
        self.poses = {}        # nom -> (x, y, yaw, t)
        self.states = {}       # nom -> etat (texte publie par le robot)
        self.last_scan = {}
        self.grid = lm.OccupancyGrid(res=float(os.environ.get('MAP_RES', '0.05')))
        self.map_sent_version = -1
        self.last_map_pub = 0.0
        self.trails = {}
        self.livmap_ts = {}    # topic -> horodatage de la 1re reception
        self.last_trails_pub = 0.0
        self.origin = None
        self.last_site_pub = 0.0
        self.contact = lm.RadioContact(lm.parse_nodes(os.environ.get('STRONG_NODES')),
                                       float(os.environ.get('UPLINK_RADIUS', '1.0')))
        self.live = os.environ.get('LIVE_TELEMETRY', '0') == '1'
        self.scan_buffer = lm.ScanBuffer()
        self.in_contact = {}      # nom -> bool (dernier etat connu, pour journaliser les passages)
        self.proposal = None      # briefing propose par l'ONA (/ona/mission_proposal)
        self.livmap_plan = None   # mission validee par le poste, envoyee a l'Executor
        latched = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                             durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.mission_pub = self.create_publisher(String, '/ona/mission', latched)
        self.create_subscription(String, '/ona/mission_proposal', self.on_mission_proposal, latched)
        for name in self.robot_names:
            self.create_subscription(Odometry, f'/{name}/odom', lambda m, n=name: self.on_robot_odom(n, m),
                                     qos_profile_sensor_data)
            self.create_subscription(LaserScan, f'/{name}/scan', lambda m, n=name: self.on_robot_scan(n, m),
                                     qos_profile_sensor_data)
            if name != 'executor':
                self.create_subscription(String, f'/{name}/explorer_status',
                                         lambda m, n=name: self.states.__setitem__(n, m.data[:48]), 10)
        self.get_logger().info(f'robots suivis (odom + LiDAR) : {self.robot_names}')

        self.create_subscription(String, '/ona/parsed_targets', self.on_target, 10)
        self.create_subscription(String, '/ona/beacons', self.on_beacon, 10)
        self.create_subscription(Odometry, '/odom', self.on_odom, 10)
        self.create_subscription(BatteryState, '/battery_state', self.on_battery, 10)
        self.create_subscription(DiagnosticArray, '/diagnostics', self.on_diag, 10)
        self.create_subscription(LaserScan, '/scan', self.on_scan, qos_profile_sensor_data)
        self.create_subscription(Odometry, '/executor/odom', self.on_exec_odom, 10)
        self.create_subscription(String, '/executor/status', self.on_exec_status, 10)
        self.exec_pub = self.create_publisher(String, '/executor/mission', 10)
        self.zone_pub = self.create_publisher(String, '/sim/zone', 10)     # idem : zone dessinee dans le dashboard
        self.reset_pub = self.create_publisher(String, '/sim/reset', 10)   # simulateurs uniquement (ignore par le vrai robot)

        self.create_timer(0.5, self.tick_telemetry)
        self.create_timer(1.0, self.tick_watchdog)
        self.create_timer(0.2, self.tick_commands)
        self.create_timer(1.0, self.tick_heartbeat)
        self.create_timer(0.5, self.tick_map)
        self.heartbeat_seq = 0
        self.plan = []          # etapes restantes du plan envoye par le poste de commandement
        self.plan_id = None

    # ---------- /ona/parsed_targets ----------
    @guarded
    def on_target(self, msg):
        now = time.time()
        try:
            raw = json.loads(msg.data)
        except ValueError:
            raw = None
        if lm.is_livmap(raw):
            self.on_livmap_targets(raw, now)
            return
        res = core.parse_target_message(msg.data, now)
        if res is None:
            self.get_logger().warn(f'cible ignoree (JSON invalide) : {msg.data[:80]}')
            return
        topic, payload = res
        self.targets[topic] = [payload, now, now]
        self.out.publish(topic, payload)
        self.n_targets_in += 1
        if self.n_targets_in == 1:
            self.get_logger().info(f'1re cible recue -> {topic}')

    def on_livmap_targets(self, raw, now):
        """JSON agrege de living_map/ona_gateway.py : toutes les cibles + les traces de balises RFID."""
        targets, trails, origin = lm.convert_livmap(raw, now)
        for topic, payload in targets:
            # horodatage fixe des la 1re reception : le message ne change que si la cible change vraiment
            payload['ts'] = self.livmap_ts.setdefault(topic, payload['ts'])
            known = topic in self.targets
            prev = self.targets.get(topic)
            # republie seulement si nouveau ou modifie (sinon le keepalive s'en charge)
            if not known or prev[0] != payload:
                self.targets[topic] = [payload, now, now]
                self.out.publish(topic, payload)
                if not known:
                    self.get_logger().info(f'nouvelle cible ONA -> {topic}')
            else:
                prev[2] = now
        self.trails = trails
        if now - self.last_trails_pub >= 2.0:
            self.last_trails_pub = now
            self.out.publish('ona/trails', {'trails': self.trails, 'ts': lm.iso_utc(now)})
        if origin and (origin != self.origin or now - self.last_site_pub >= 10.0):
            self.origin = origin
            self.last_site_pub = now
            self.out.publish('ona/site', {'origin': origin, 'ts': lm.iso_utc(now)})

    # ---------- robots de living_map_ws : odometrie + LiDAR ----------
    @guarded
    def on_robot_odom(self, name, msg):
        p, q = msg.pose.pose.position, msg.pose.pose.orientation
        self.poses[name] = (p.x, p.y, core.quat_to_yaw(q.x, q.y, q.z, q.w), time.time())

    @guarded
    def on_robot_scan(self, name, msg):
        now = time.time()
        pose = self.poses.get(name)
        if pose is None or now - pose[3] > 1.0 or now - self.last_scan.get(name, 0.0) < SCAN_PERIOD_S:
            return
        self.last_scan[name] = now
        scan = (pose[0], pose[1], pose[2], list(msg.ranges), msg.angle_min, msg.angle_increment,
                msg.range_min, msg.range_max)
        if self.live or self.contact.in_contact(name, pose[0], pose[1]):
            self.integrate_scans(name, self.scan_buffer.flush(name) + [scan])
        else:
            self.scan_buffer.add(name, scan)   # garde a bord : pas de radio ici

    def integrate_scans(self, name, scans):
        for (x, y, yaw, ranges, amin, ainc, rmin, rmax) in scans:
            self.grid.integrate(x, y, yaw, ranges, amin, ainc, rmin, rmax, sensor_dx=LIDAR_DX)
        if len(scans) > 5:
            self.get_logger().info(f'{name} au relais : {len(scans)} scans LiDAR rapatries sur la carte')

    def check_contact(self, name, x, y):
        """Passage pres d'un relais : on vide les scans gardes a bord, et on le journalise."""
        ok = self.live or self.contact.in_contact(name, x, y)
        if ok and self.scan_buffer.pending(name):
            self.integrate_scans(name, self.scan_buffer.flush(name))
        if ok != self.in_contact.get(name):
            self.in_contact[name] = ok
        return ok

    # ---------- mission : proposee par l'ONA, validee au poste, lue par l'Executor ----------
    @guarded
    def on_mission_proposal(self, msg):
        try:
            prop = json.loads(msg.data)
        except ValueError:
            return
        if isinstance(prop, dict) and isinstance(prop.get('targets'), list):
            first = self.proposal is None
            self.proposal = prop
            if first:
                self.get_logger().info('briefing propose par l\'ONA recu : en attente de validation au poste de commandement')

    def start_livmap_plan(self, payload, now):
        """Plan valide par l'operateur -> /ona/mission (format living_map) : l'Executor part avec CE briefing."""
        ids = [it.get('id') for it in payload.get('items', []) if isinstance(it, dict)]
        exec_state = str(self.exec_status.get('state', 'wait_briefing')).lower()
        if exec_state not in ('wait_briefing', 'unknown', ''):
            self.emit_event({'key': f'plan-refused-{payload.get("planId")}', 'type': 'system', 'severity': 'warn',
                             'now': now, 'pos': (0.0, 0.0),
                             'note': "Plan refusé : l'Executor est déjà dans la zone sans radio, il n'est plus joignable"})
            return True
        mission = lm.plan_to_mission(self.proposal, ids, str(payload.get('planId')), str(payload.get('createdBy', 'cp')))
        if mission is None:
            return False
        self.mission_pub.publish(String(data=json.dumps(mission)))
        self.livmap_plan = {'id': f"M-{payload.get('planId')}", 'ids': ids, 'since': now}
        upd = {'id': self.livmap_plan['id'], 'targetRobot': 'executor', 'status': 'active',
               'objective': f"Briefing valide au poste : {' -> '.join(ids)}",
               'target': {'beaconId': None, 'pos': None}, 'ts': lm.iso_utc(now)}
        self.out.publish(f"missions/{upd['id']}", upd)
        self.last_mission_pub = now
        self.get_logger().warn(f"BRIEFING VALIDE AU POSTE -> /ona/mission : {ids}")
        return True

    @guarded
    def tick_map(self):
        now = time.time()
        if self.grid.version != self.map_sent_version and now - self.last_map_pub >= MAP_PERIOD_S:
            m = self.grid.to_message(now)
            if m:
                self.out.publish('ona/map', m)
                self.map_sent_version = self.grid.version
                self.last_map_pub = now
                if self.grid.scans and self.map_sent_version > 0 and m['scans'] <= 10:
                    self.get_logger().info(f"carte LiDAR : {m['w']}x{m['h']} cellules ({len(m['data'])} octets)")

    # ---------- /ona/beacons ----------
    @guarded
    def on_beacon(self, msg):
        now = time.time()
        try:
            res = core.convert_beacon(json.loads(msg.data), now)
        except ValueError:
            res = None
        if res is None:
            self.get_logger().warn(f'balise ignoree (JSON invalide) : {msg.data[:80]}')
            return
        topic, payload, event = res
        first = payload['id'] not in self.beacons
        self.beacons[payload['id']] = {'payload': payload, 'last_pub': now}
        self.out.publish(topic, payload)
        if first:
            self.dispatch.add(payload['id'], event['severity'] if event else 'info')
            self.get_logger().info(f"nouvelle balise {payload['id']} -> {topic}")
            if event:
                self.emit_event(event)

    # ---------- Writer : capteurs / sante ----------
    @guarded
    def on_odom(self, msg):
        now = time.time()
        p, q = msg.pose.pose.position, msg.pose.pose.orientation
        self.pos = (p.x, p.y)
        self.theta = core.quat_to_yaw(q.x, q.y, q.z, q.w)
        self.odom_t = now
        self.health.touch('odom', now)

    @guarded
    def on_battery(self, msg):
        self.batt_pct = core.battery_pct(msg.percentage)
        self.health.touch('battery', time.time())

    @guarded
    def on_scan(self, _msg):
        self.health.touch('scan', time.time())

    @guarded
    def on_diag(self, msg):
        now = time.time()
        self.health.touch('diagnostics', now)
        for st in msg.status:
            for ev in self.health.update_diag(st.name, core.level_int(st.level), st.message, now):
                self.emit_event(ev)

    def emit_event(self, ev):
        topic, payload = core.make_event_payload(ev, self.pos, self.robot_id, time.time())
        self.out.publish(topic, payload)
        self.get_logger().info(f"evenement [{ev['severity']}] {ev['note']}")

    # ---------- Executor ----------
    @guarded
    def on_exec_odom(self, msg):
        p, q = msg.pose.pose.position, msg.pose.pose.orientation
        self.exec_pos = (p.x, p.y)
        self.exec_theta = core.quat_to_yaw(q.x, q.y, q.z, q.w)
        self.exec_t = time.time()

    @guarded
    def on_exec_status(self, msg):
        try:
            st = json.loads(msg.data)
        except ValueError:
            st = None
        if not isinstance(st, dict):
            # living_map_ws : l'Executor publie son etat en texte (ex. GO_FIRE, DELIVER...)
            self.exec_status = {**self.exec_status, 'state': msg.data.strip().lower()[:48]}
            return
        self.exec_status = st
        now = time.time()
        upd = self.missions.on_executor_status(st, now)
        if upd:
            self.out.publish(f"missions/{upd['id']}", upd)
            self.last_mission_pub = now
            self.get_logger().info(f"mission {upd['id']} -> {upd['status']}")
            if upd['status'] == 'done' and self.plan:
                self.next_plan_step(now)
            if upd['status'] == 'done' and upd['target']['beaconId']:
                bid = upd['target']['beaconId']
                self.emit_event({'key': f'beacon-{bid}', 'type': 'system', 'severity': 'info', 'now': now,
                                 'note': f'Executor reached {bid}: mission {upd["id"]} done',
                                 'pos': (upd['target']['pos']['x'], upd['target']['pos']['y'])})

    # ---------- commandes du dashboard ----------
    @guarded
    def tick_commands(self):
        while True:
            try:
                topic, text = self.out.commands.get_nowait()
            except queue.Empty:
                return
            self.handle_command(topic, text)

    def start_mission(self, payload, beacons, now):
        res = self.missions.assign(payload, beacons, now)
        if res is None:
            self.get_logger().warn(f"assign-mission ignoree : balise inconnue ({payload.get('beaconId')})")
            return False
        mission, ros_cmd = res
        self.dispatch.mark(mission['target']['beaconId'])
        self.out.publish(f"missions/{mission['id']}", mission)
        self.last_mission_pub = now
        self.exec_pub.publish(String(data=json.dumps(ros_cmd)))
        dest = mission['target']['beaconId'] or f"({mission['target']['pos']['x']:.1f}, {mission['target']['pos']['y']:.1f})"
        self.get_logger().info(f"mission {mission['id']} : Executor -> {dest}")
        return True

    def start_plan(self, payload, now):
        if self.proposal is not None and self.start_livmap_plan(payload, now):
            return
        return self.start_plan_sim(payload, now)

    def start_plan_sim(self, payload, now):
        """Plan du poste de commandement (ordre propose par l'IA, valide par l'operateur) :
        remplace la mission en cours, puis les etapes s'enchainent a chaque mission terminee."""
        items = [it for it in payload.get('items', []) if isinstance(it, dict) and isinstance(it.get('pos'), dict)]
        if not items:
            self.get_logger().warn('assign-plan ignore : aucune etape valide')
            return
        if self.missions.busy():
            res = self.missions.cancel({}, now)
            if res:
                self.out.publish(f"missions/{res[0]['id']}", res[0])
                self.exec_pub.publish(String(data=json.dumps(res[1])))
        self.plan_id = payload.get('planId')
        self.plan = items
        self.get_logger().info(f"plan {self.plan_id} : {[it.get('id') for it in items]}")
        self.next_plan_step(now)

    def next_plan_step(self, now):
        beacons = {k: v['payload'] for k, v in self.beacons.items()}
        while self.plan:
            it = self.plan.pop(0)
            bid = it.get('beaconId') if it.get('beaconId') in beacons else None
            pos = {'x': float(it['pos']['x']), 'y': float(it['pos']['y'])}
            if self.start_mission({'beaconId': bid, 'target': {'pos': pos},
                                   'objective': f"{self.plan_id or 'Plan'} : {it.get('id')}"}, beacons, now):
                return

    def tick_heartbeat(self):
        self.heartbeat_seq += 1
        self.out.publish('ona/heartbeat', {'timestamp': time.time(), 'seq': self.heartbeat_seq, 'source': 'ona'}, qos=0)

    def auto_dispatch(self):
        """Executor autonome : des qu'il est libre, il part vers la prochaine balise connue."""
        if self.plan:
            return  # un plan du poste de commandement est en cours : il a priorite
        bid = self.dispatch.next(self.missions.busy())
        if bid is None:
            return
        now = time.time()
        beacons = {k: v['payload'] for k, v in self.beacons.items()}
        if self.start_mission({'beaconId': bid, 'objective': f'Auto: inspect {bid}'}, beacons, now):
            b = beacons[bid]
            self.emit_event({'key': f'dispatch-{bid}', 'type': 'system', 'severity': 'info', 'now': now,
                             'note': f'Executor auto-dispatched to beacon {bid}',
                             'pos': (b['pos']['x'], b['pos']['y'])})

    def set_zone(self, polygon):
        """Zone dessinee dans le dashboard : les simulateurs la respectent et repartent de zero."""
        pts = zone.valid_polygon(polygon)
        if not pts:
            self.get_logger().warn('set-zone ignoree : polygone invalide')
            return
        self.reset_map(notify=False)
        self.zone_pub.publish(String(data=json.dumps({'polygon': [[round(x, 2), round(y, 2)] for x, y in pts]})))
        self.get_logger().info(f'ZONE : nouveau polygone de {len(pts)} sommets')

    def reset_map(self, notify=True):
        """Bouton Reset : on oublie cibles, balises et mission ; les simulateurs repartent de zero."""
        if self.missions.busy():
            self.exec_pub.publish(String(data=json.dumps({'cancel': True, 'mission_id': self.missions.current['id']})))
        self.missions.current = None
        self.beacons.clear()
        self.targets.clear()
        self.grid.reset()
        self.scan_buffer.clear()
        self.map_sent_version = -1
        self.trails = {}
        self.livmap_ts = {}
        self.dispatch = core.AutoDispatcher(enabled=self.dispatch.enabled)
        if notify:
            self.reset_pub.publish(String(data='reset'))
        self.get_logger().info('RESET : carte remise a zero (cibles, balises, mission)')

    def handle_command(self, topic, text):
        parsed = core.parse_command(topic, text)
        if parsed is None:
            return
        action, payload = parsed
        now = time.time()
        beacons = {k: v['payload'] for k, v in self.beacons.items()}
        if action == 'assign-plan':
            self.start_plan(payload, now)
        elif action == 'assign-mission':
            self.plan = []
            self.start_mission(payload, beacons, now)
        elif action == 'reset-map':
            self.reset_map()
        elif action == 'set-zone':
            self.set_zone(payload.get('polygon'))
        elif action == 'cancel-mission' and self.livmap_plan is not None:
            exec_state = str(self.exec_status.get('state', 'wait_briefing')).lower()
            if exec_state in ('wait_briefing', 'unknown', ''):
                self.mission_pub.publish(String(data=json.dumps({'targets': [], 'trails': {}})))
                upd = {'id': self.livmap_plan['id'], 'targetRobot': 'executor', 'status': 'cancelled',
                       'objective': 'Briefing retire avant l\'entree de l\'Executor',
                       'target': {'beaconId': None, 'pos': None}, 'ts': lm.iso_utc(now)}
                self.out.publish(f"missions/{upd['id']}", upd)
                self.livmap_plan = None
            else:
                self.emit_event({'key': f'cancel-refused-{int(now)}', 'type': 'system', 'severity': 'warn', 'now': now,
                                 'pos': (0.0, 0.0),
                                 'note': "Annulation impossible : l'Executor est dans la zone sans radio, il n'est plus joignable"})
        elif action == 'cancel-mission':
            self.plan = []
            res = self.missions.cancel({}, now)
            if res:
                mission, ros_cmd = res
                self.out.publish(f"missions/{mission['id']}", mission)
                self.exec_pub.publish(String(data=json.dumps(ros_cmd)))
                self.get_logger().info(f"mission {mission['id']} annulee")

    # ---------- timers ----------
    @guarded
    def tick_telemetry(self):
        now = time.time()
        # ts = derniere odom recue (pas "maintenant") : si le noeud meurt, le robot vieillit
        # sur le dashboard (STALE -> LOST) au lieu de rester faussement LIVE.
        if self.odom_t is not None:
            topic, payload = core.make_telemetry(
                self.robot_id, self.pos, self.theta, self.batt_pct, self.health.robot_state(), self.odom_t)
            self.out.publish(topic, payload)
        if self.exec_t is not None and 'executor' not in self.poses:
            topic, payload = core.make_telemetry(
                'executor', self.exec_pos, self.exec_theta, self.exec_status.get('battery'),
                str(self.exec_status.get('state', 'unknown')), self.exec_t)
            self.out.publish(topic, payload)
        for name, (x, y, yaw, t) in self.poses.items():
            # pas de radio dans la zone : position transmise seulement au contact d'un relais
            if not self.check_contact(name, x, y):
                continue
            state = self.states.get(name, 'exploring' if name.startswith('writer') else 'unknown')
            if name == 'executor':
                state = str(self.exec_status.get('state', state))
            topic, payload = core.make_telemetry(name, (x, y), yaw, None, state, t)
            self.out.publish(topic, payload)
        if self.livmap_plan and self.in_contact.get('executor'):
            st = str(self.exec_status.get('state', '')).lower()
            if st in ('finished', 'done') and now - self.livmap_plan['since'] > 5:
                upd = {'id': self.livmap_plan['id'], 'targetRobot': 'executor', 'status': 'done',
                       'objective': f"Executor revenu a l'entree : {' -> '.join(self.livmap_plan['ids'])}",
                       'target': {'beaconId': None, 'pos': None}, 'ts': lm.iso_utc(now)}
                self.out.publish(f"missions/{upd['id']}", upd)
                self.livmap_plan = None
        # keepalive (ts d'origine conserve) : cibles, balises, mission
        for t, rec in list(self.targets.items()):
            if now - rec[2] > TARGET_TTL_S:
                del self.targets[t]
            elif now - rec[1] >= KEEPALIVE_S:
                self.out.publish(t, rec[0])
                rec[1] = now
        for b in self.beacons.values():
            if now - b['last_pub'] >= BEACON_KEEPALIVE_S:
                self.out.publish(f"beacons/{b['payload']['id']}", b['payload'])
                b['last_pub'] = now
        if self.missions.current and now - self.last_mission_pub >= BEACON_KEEPALIVE_S:
            m = self.missions.snapshot(now)
            self.out.publish(f"missions/{m['id']}", m)
            self.last_mission_pub = now

    @guarded
    def tick_watchdog(self):
        self.auto_dispatch()
        for ev in self.health.check_silence(time.time()):
            self.emit_event(ev)


def main():
    rclpy.init()
    node = RosMqttBridge()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
