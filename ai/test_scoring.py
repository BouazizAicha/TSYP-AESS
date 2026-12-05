"""Tests du moteur de décision. Lancer : python3 -m unittest discover -s ai"""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from scoring import DecisionEngine  # noqa: E402

CFG = json.loads((Path(__file__).resolve().parent.parent / "config" / "event-types.json").read_text(encoding="utf-8"))
LAT, LON = 36.8065, 10.1815
M = 1 / 111_320  # un mètre en degrés de latitude


def msg(tid, etype, ts, dy=0.0, conf=0.9, sigma=2.0):
    return {"target_id": tid, "event_type": etype, "timestamp": ts, "latitude": LAT + dy * M,
            "longitude": LON, "confidence": conf, "sigma_x": sigma, "sigma_y": sigma}


class DecisionEngineTest(unittest.TestCase):
    def setUp(self):
        self.e = DecisionEngine(CFG)
        self.now = 1_000_000.0

    def by_id(self, result, tid):
        return next(t for t in result["targets"] if t["target_id"] == tid)

    def test_score_equals_sum_of_contributions(self):
        self.e.ingest(msg("T-1", "victim", self.now), self.now)
        t = self.by_id(self.e.evaluate(self.now), "T-1")
        self.assertAlmostEqual(t["score"], sum(c["points"] for c in t["contributions"]), places=1)

    def test_victim_near_fire_ranks_first(self):
        self.e.ingest(msg("T-near", "victim", self.now, dy=0), self.now)
        self.e.ingest(msg("T-far", "victim", self.now, dy=200), self.now)
        self.e.ingest(msg("F-1", "fire", self.now, dy=8), self.now)
        r = self.e.evaluate(self.now)
        near, far = self.by_id(r, "T-near"), self.by_id(r, "T-far")
        self.assertGreater(near["score"], far["score"])
        self.assertTrue(any(c["factor"] == "proximity" for c in near["contributions"]))
        # le feu qui menace une victime passe d'abord (l'Executor emporte une balle extinctrice), puis les victimes
        ids = r["mission_proposal"]["target_ids"]
        self.assertEqual(ids[0], "F-1")
        self.assertLess(ids.index("T-near"), ids.index("T-far"))

    def test_restarted_source_is_accepted_and_flags_do_not_pile_up(self):
        self.e.ingest(msg("V-1", "victim", self.now + 100), self.now)
        for k in range(10):                                   # simulation relancée : horodatage plus ancien, répété
            self.e.ingest(msg("V-1", "victim", self.now + 10, dy=3), self.now + k)
            t = self.by_id(self.e.evaluate(self.now + k), "V-1")
            self.assertLessEqual(len(t["flags"]), 5)
        self.assertTrue(any("redémarrée" in f for f in t["flags"]))
        self.assertEqual(self.e.tracks["V-1"].report.timestamp, self.now + 10)

    def test_forgets_targets_no_longer_published(self):
        self.e.ingest(msg("OLD", "victim", self.now), self.now)
        self.e.ingest(msg("NEW", "victim", self.now), self.now)
        self.e.ingest(msg("NEW", "victim", self.now + 400), self.now + 400)
        ids = [t["target_id"] for t in self.e.evaluate(self.now + 400)["targets"]]
        self.assertEqual(ids, ["NEW"])

    def test_ona_staleness_is_the_reference(self):
        m = msg("V-ona", "victim", self.now - 30, conf=0.92)
        m["ona"] = {"pod": 0.40, "sigma": 0.6, "status": "RESCOUT", "ageS": 300.0, "timeScale": 10.0}
        self.e.ingest(m, self.now)
        r = self.e.evaluate(self.now)
        t = self.by_id(r, "V-ona")
        conf = next(c for c in t["contributions"] if c["factor"] == "confidence")
        self.assertEqual(conf["points"], 8.0)                       # 20 x pod de l'ONA
        self.assertIn("ONA", conf["label"])
        self.assertEqual(t["status"], "STALE")
        self.assertTrue(any("RESCOUT" in lim for lim in t["limits"]))
        self.assertNotIn("V-ona", r["mission_proposal"]["target_ids"])   # l'opérateur peut l'ajouter lui-même

    def test_position_jump_is_flagged_and_discarded(self):
        self.e.ingest(msg("T-1", "victim", self.now, dy=0), self.now)
        self.e.ingest(msg("T-1", "victim", self.now + 5, dy=80), self.now + 5)
        t = self.by_id(self.e.evaluate(self.now + 5), "T-1")
        self.assertTrue(any("Saut de position" in f for f in t["flags"]))
        self.assertAlmostEqual(self.e.tracks["T-1"].report.lat, LAT, places=6)

    def test_replay_is_flagged(self):
        self.e.ingest(msg("T-1", "victim", self.now), self.now)
        self.e.ingest(msg("T-1", "victim", self.now - 30), self.now)
        t = self.by_id(self.e.evaluate(self.now), "T-1")
        self.assertTrue(any("rejeu" in f for f in t["flags"]))

    def test_lost_target_is_off_and_excluded_from_mission(self):
        self.e.ingest(msg("T-old", "victim", self.now - 500), self.now)
        r = self.e.evaluate(self.now)
        t = self.by_id(r, "T-old")
        self.assertEqual(t["status"], "LOST")
        self.assertEqual(t["level"], "off")
        self.assertNotIn("T-old", r["mission_proposal"]["target_ids"])


if __name__ == "__main__":
    unittest.main()
