"""Tests sans ROS : carte LiDAR (sur l'arène usar_maze de living_map_ws) et conversion du JSON de l'ONA."""
import base64
import math
import os
import sys
import zlib

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
import livmap_core as lm  # noqa: E402

# Murs de worlds/usar_maze.world (centre x, centre y, taille x, taille y)
WALLS = [(4.5, 3, 10.15, 0.15), (4.5, -3, 10.15, 0.15), (-0.5, 0, 0.15, 6), (9.5, 0, 0.15, 6),
         (4.75, 0, 5.5, 0.15), (4.5, 0.8, 0.15, 1.6), (5.5, -0.8, 0.15, 1.6)]


def fake_scan(px, py, yaw, n=360, rmax=8.0):
    """LiDAR simulé : distance au premier mur pour chaque rayon (comme le capteur Gazebo, 360 rayons)."""
    out = []
    for i in range(n):
        a = -math.pi + i * 2 * math.pi / n + yaw
        dx, dy = math.cos(a), math.sin(a)
        best = math.inf
        for cx, cy, sx, sy in WALLS:
            x0, x1, y0, y1 = cx - sx / 2, cx + sx / 2, cy - sy / 2, cy + sy / 2
            tmin, tmax = 0.0, rmax
            ok = True
            for o, d, lo, hi in ((px, dx, x0, x1), (py, dy, y0, y1)):
                if abs(d) < 1e-9:
                    if not lo <= o <= hi:
                        ok = False
                    continue
                t1, t2 = (lo - o) / d, (hi - o) / d
                tmin, tmax = max(tmin, min(t1, t2)), min(tmax, max(t1, t2))
            if ok and tmin <= tmax and tmin < best:
                best = tmin
        out.append(best if best < rmax else math.inf)
    return out


def build_demo_grid():
    g = lm.OccupancyGrid(res=0.05)
    path = [(0.25, 0.75), (1.25, 1.25), (2.5, 2.3), (4.5, 2.27), (5.5, 1.75), (7.6, 1.5), (8.5, 1.0),
            (1.0, -0.6), (2.2, -2.2), (3.6, -1.2), (4.8, -2.27), (6.3, -1.15), (7.9, -0.9), (8.7, -2.2)]
    for (ax, ay), (bx, by) in zip(path, path[1:]):
        yaw = math.atan2(by - ay, bx - ax)
        for k in range(6):
            x, y = ax + (bx - ax) * k / 6, ay + (by - ay) * k / 6
            g.integrate(x, y, yaw, fake_scan(x, y, yaw), -math.pi, 2 * math.pi / 360, 0.15, 8.0)
    return g


def cell(g, x, y):
    c = g.cells()
    return c[int((y - g.y0) / g.res), int((x - g.x0) / g.res)]


def test_walls_and_free_space():
    g = build_demo_grid()
    assert cell(g, 2.0, 2.93) == 2         # face intérieure du mur nord
    assert cell(g, 3.0, 0.08) == 2         # face nord du mur central
    assert cell(g, 2.0, 1.5) == 1          # couloir nord : libre
    assert cell(g, 6.0, -2.0) == 1         # aile sud : libre
    assert cell(g, g.x0 + 0.01, g.y0 + 0.01) == 0   # derrière les murs extérieurs : inconnu


def test_message_roundtrip():
    g = build_demo_grid()
    m = g.to_message(1_800_000_000.0)
    raw = zlib.decompress(base64.b64decode(m['data']))
    assert len(raw) == m['w'] * m['h']
    assert len(m['data']) < 60_000
    assert np.array_equal(np.frombuffer(raw, dtype=np.uint8).reshape(m['h'], m['w']), g.cells())


def test_convert_livmap():
    raw = {'stamp': 100.0, 'origin': [36.8992, 10.1897], 'rejected_packets': 0,
           'targets': [{'writer': 'writer2', 'seq': 14, 'event_code': 1, 'x': 7.0, 'y': -1.2, 'ex': 7.3, 'ey': -1.9,
                        'timestamp': 90, 'pod0': 0.92, 'pod': 0.9, 'sigma': 0.2},
                       {'writer': 'writer1', 'seq': 3, 'event_code': 0, 'x': 1, 'y': 1, 'timestamp': 50}],
           'trails': {'writer1': [{'seq': 1, 'x': 0.25, 'y': 0.75}, {'seq': 2, 'x': 1.5, 'y': 1.3}]}}
    targets, trails, origin = lm.convert_livmap(raw, now_wall=1_800_000_000.0)
    assert len(targets) == 1
    topic, p = targets[0]
    assert topic == 'targets/victim-writer2-14' and p['eventType'] == 'victim'
    assert p['pos'] == {'x': 7.3, 'y': -1.9} and p['confidence'] == 0.92
    assert p['ts'].startswith('2027-01-15T08:00:') or p['ts'].endswith('Z')   # 10 s avant maintenant
    assert trails == {'writer1': [[0.25, 0.75], [1.5, 1.3]]}
    assert origin == [36.8992, 10.1897]
    assert lm.is_livmap(raw) and not lm.is_livmap({'target_id': 'x'})


if __name__ == '__main__':
    test_walls_and_free_space(); test_message_roundtrip(); test_convert_livmap()
    g = build_demo_grid()
    print('ok', g.cells().shape, len(g.to_message(0)['data']), 'octets')


def test_radio_contact_rules():
    c = lm.RadioContact(lm.parse_nodes(None), radius=1.0)
    assert c.in_contact('writer1', 0.3, 0.2)            # à l'entrée (ONA)
    assert c.in_contact('writer1', 4.9, 2.2)            # près du relais (4.75, 2.5)
    assert not c.in_contact('writer1', 2.5, 2.3)        # entre deux relais : pas de radio
    assert c.in_contact('writer1', 0.0, 2.3)            # garé près de l'entrée : à portée de l'ONA
    assert c.in_contact('executor', 0.25, 0.0)          # l'Executor ne parle qu'à l'entrée
    assert not c.in_contact('executor', 4.9, 2.2)       # ... même près d'un relais
    assert not c.in_contact('executor', 6.8, 0.75)      # en mission : injoignable
    assert lm.parse_nodes('1,2;3,4') == [(1.0, 2.0), (3.0, 4.0)]


def test_scan_buffer_flushes_at_relay():
    b = lm.ScanBuffer(max_scans=3)
    for i in range(5):
        b.add('writer1', (i,))
    assert b.pending('writer1') == 3                    # on garde les plus récents
    assert [s[0] for s in b.flush('writer1')] == [2, 3, 4]
    assert b.pending('writer1') == 0


def test_staleness_from_ona_and_mission_plan():
    raw = {'stamp': 100.0, 'origin': [36.8992, 10.1897],
           'targets': [{'writer': 'writer2', 'seq': 14, 'event_code': 1, 'x': 7.0, 'y': -1.2, 'ex': 7.3, 'ey': -1.9,
                        'range': 0.7, 'dir': 4.7, 'timestamp': 90, 'pod0': 0.92, 'pod': 0.41, 'sigma': 0.55,
                        'status': 'RESCOUT', 'age_s': 100.0},
                       {'writer': 'writer1', 'seq': 7, 'event_code': 2, 'x': 6.5, 'y': 1.4, 'ex': 6.8, 'ey': 0.75,
                        'range': 0.7, 'dir': 5.0, 'timestamp': 95, 'pod0': 0.9, 'pod': 0.88, 'sigma': 0.2,
                        'status': 'ACTIVE', 'age_s': 50.0}],
           'trails': {'writer1': [{'seq': 7, 'x': 6.5, 'y': 1.4}], 'writer2': [{'seq': 14, 'x': 7.0, 'y': -1.2}]}}
    targets, _, _ = lm.convert_livmap(raw, now_wall=1_800_000_000.0)
    p = dict(targets)['targets/victim-writer2-14']
    assert p['staleness'] == {'pod': 0.41, 'sigma': 0.55, 'status': 'RESCOUT', 'ageS': 100.0, 'timeScale': 10.0}
    assert p['uncertainty']['sigmaX'] == 0.55
    # le briefing de l'ONA, dans l'ordre où l'Executor le traitera (feu d'abord) ; RESCOUT ignoré
    raw['targets'][0]['status'] = 'ACTIVE'
    assert lm.briefing_order(raw) == ['fire-writer1-7', 'victim-writer2-14']
    raw['targets'][0]['status'] = 'RESCOUT'
    assert lm.briefing_order(raw) == ['fire-writer1-7']
    assert lm.briefing_order({'targets': []}) == [] and lm.briefing_order(None) == []
