# Contrat ONA ↔ poste de commandement (phase 2)

Flux : `ROS 2 → ros2/ros_mqtt_bridge.py → MQTT (TLS mutuel, messages signés) → serveur NestJS → WebSocket chiffré → dashboard`.
Le dashboard ne parle jamais directement aux robots. Les topics et les charges utiles de la phase 1 sont conservés ;
la phase 2 ajoute la sécurité, quelques champs facultatifs, le battement de cœur et les plans de mission.

## Transport

- Broker Mosquitto, port **8883**, TLS 1.2+ avec **certificat client obligatoire** + mot de passe par composant (`scripts/setup.py`).
- Chaque message de l'ONA est enveloppé et **signé Ed25519** par l'ONA :
  `{"v":1,"kid":"ona","ts":"<epoch s>","nonce":"<hex>","data":"<JSON du message>","sig":"<base64>"}`.
- Chaque commande du poste de commandement est signée de la même façon avec `"kid":"cp"`.
- Rejet : signature invalide, émetteur inconnu, message de plus de 10 min, nonce déjà vu, format hors contrat, plus de 256 Ko.
- Code de référence : `pycommon/signing.py` (Python) et `backend/src/signing.ts` (Node.js), compatibles entre eux.

## MQTT : ONA → poste de commandement

Unités : mètres dans le repère local (x = est, y = nord, origine = point d'ancrage de `config/site.json`).
Temps : ISO-8601 UTC **de la source** (jamais l'heure de réception : une information gardée pendant une coupure arrive déjà vieillie).

| Topic | Contenu | Nouveau en phase 2 |
|---|---|---|
| `targets/<id>` | `{ id, pos:{x,y}, theta?, ts, confidence, source, status: tracked\|lost, uncertainty:{sigmaX,sigmaY,angleDeg} }` | `eventType?` (`victim`, `fire`, `gas`, `structural`, `hazard`, `obstacle`), `severity?` |
| `beacons/<id>` | `{ id, pos, info, source, ts (= instant du dépôt), status: active\|expired }` | `eventType?`, `severity?` |
| `events/<id>` | `{ id, type: hazard\|victim\|obstacle\|system, pos, severity: info\|warn\|critical, source, ts, note }` | — |
| `robots/<id>` | `{ id, pos, theta, batteryPct, state, source, ts }` ; `state` : `exploring`, `degraded`, `fault(<capteur>)`, `node-down`, ou l'état de l'Executor | — |
| `missions/<id>` | `{ id, targetRobot, objective, target:{beaconId,pos}, status: pending\|active\|done\|cancelled\|failed, updatedAt, ts }` | — |
| `ona/heartbeat` | `{ timestamp (epoch s), seq, source }`, 1 Hz | nouveau |

Le bridge republie cibles, balises et mission toutes les 3 à 5 s avec leur horodatage d'origine (les clients qui
arrivent en cours de route convergent). Une cible sans nouvelle depuis 3 min n'est plus republiée.

## MQTT : poste de commandement → ONA (`cmd/<action>`)

Enveloppe de commande (dans `data`) : `{ kind:'cmd', id, ts, source:'dashboard', payload:{ action, ... } }`.

| Action | Payload | Effet |
|---|---|---|
| `assign-plan` (phase 2) | `{ planId, createdBy, items:[{ id, beaconId?, pos:{x,y} }], objective }` | annule la mission en cours ; l'Executor visite les étapes dans l'ordre, une mission `M-n` par étape |
| `assign-mission` | `{ beaconId }` ou `{ target:{pos} }` | une seule destination (compatibilité phase 1) |
| `cancel-mission` | `{}` | annule la mission en cours et le reste du plan |
| `reset-map`, `set-zone` | comme en phase 1 | simulateurs uniquement |

Sans plan en cours, l'Executor reste autonome (`AUTO_DISPATCH`) : il part vers chaque nouvelle balise, par sévérité.

## Poste de commandement → navigateur

Socket.IO sur HTTPS (même port que le dashboard, 3001), jeton JWT obligatoire à la connexion.
Le serveur pousse un instantané par seconde (`snapshot` : cibles et balises avec fraîcheur et incertitude
vieillie, robots, missions, plans, IA, état du lien, intégrité) et les entrées du journal (`journal`).
Actions acceptées (rôle opérateur, 10 par 10 s au plus) : `mission:send`, `mission:cancel`, `target:ack`.

## Topics ROS 2 (inchangés)

`/ona/parsed_targets` et `/ona/beacons` (String JSON : `target_id|id`, `timestamp|ts`, `latitude/longitude` ou `x/y`,
`confidence`, `sigma_x`, `sigma_y`, `orientation`, `event_type`, `severity`, `info`), `/odom`, `/battery_state`,
`/diagnostics`, `/scan`, `/executor/odom`, `/executor/status`, `/executor/mission`.
Ajout phase 2 : `/viz/map` (GeoJSON), `/viz/robots/<id>/fix` et des lignes `/diagnostics` par cible, pour Foxglove.

## Points à confirmer avec la Team 1

- Le champ `event_type` des cibles (sans lui, une cible est classée « Cible » avec un poids par défaut).
- Le sens de `orientation` (supposé : degrés, sens trigonométrique depuis l'est).
- Les coordonnées GPS du point d'ancrage (`config/site.json` et `ANCHOR_LAT/ANCHOR_LON` du bridge).

## Phase 2 : simulation de l'équipe (living_map_ws) et carte LiDAR

Le pont (`ros2/ros_mqtt_bridge.py`) reconnaît aussi le JSON agrégé publié par `living_map/ona_gateway.py`
sur `/ona/parsed_targets` (`{stamp, origin, targets, trails}`). Conversion : `ros2/livmap_core.py`.

| Topic MQTT | Contenu | Fréquence |
|---|---|---|
| `targets/<type>-<writer>-<seq>` | une cible par événement HUMAN / FIRE / HAZARD (`eventType` : victim, fire, hazard), position de l'événement (`ex`, `ey`) | à chaque changement + keepalive 3 s |
| `robots/<nom>` | pose de `writer1`, `writer2`, `executor` (`/<nom>/odom`) ; variable `ROBOTS` | 2 Hz, **seulement au contact d'un relais** |
| `ona/map` | carte construite avec les scans LiDAR (`/<nom>/scan`) **rapatriés aux relais** : grille d'occupation `{res, x0, y0, w, h, encoding: "u8-zlib-base64", data}`, cellules 0 inconnu / 1 libre / 2 mur, ligne 0 = sud | toutes les 2 s si elle a changé |
| `ona/trails` | `{trails: {writer1: [[x, y], ...]}}` : balises RFID déposées, dans l'ordre | toutes les 2 s |
| `ona/site` | `{origin: [lat, lon]}` : origine GPS du repère (mission.yaml) ; le poste l'utilise pour placer la carte | toutes les 10 s |

Les cibles portent aussi `staleness` : `{pod, sigma, status: ACTIVE|RESCOUT, ageS, timeScale}`, le vieillissement
calculé par l'ONA. Le poste et l'IA l'affichent tel quel : l'opérateur voit exactement ce que l'Executor recevra.

**Zéro radio dans la zone.** Un Writer ne transmet qu'à moins de 1 m d'un Strong Node (`STRONG_NODES`, valeurs de
`mission.yaml`, rayon `UPLINK_RADIUS` comme `writer_rta`) ; l'Executor seulement à l'entrée. Entre deux relais, ses
scans LiDAR restent à bord (`ScanBuffer`) et arrivent d'un coup au relais suivant. `LIVE_TELEMETRY=1` : tout en direct
(débogage seulement).

**Mission validée au poste.** Avec `cp_approval:=true` (patch `integration/patch_living_map_ws.py`), l'ONA publie son
briefing sur `/ona/mission_proposal`. L'opérateur envoie le plan (`cmd/assign-plan`, signé) ; le pont publie sur
`/ona/mission` (latched, format living_map) les seules cibles choisies, dans son ordre (`cp_order`), une cible RESCOUT
gardée par l'opérateur étant forcée ACTIVE. Une fois l'Executor entré, plan et annulation sont refusés : il n'est
plus joignable.

Tous ces messages sont signés par l'ONA (Ed25519), comme les autres. Repère : celui de l'ONA (= monde Gazebo),
en mètres, origine à l'entrée. Aucun plan n'est fourni à l'avance : la carte vient uniquement du LiDAR.
