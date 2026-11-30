"""Tests des signatures Ed25519. Lancer : python3 -m unittest discover -s tests"""
import json
import sys
import time
import unittest
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pycommon.signing import SignatureError, Verifier, sign  # noqa: E402


class SigningTest(unittest.TestCase):
    def setUp(self):
        self.key = Ed25519PrivateKey.generate()
        self.v = Verifier({"ona": self.key.public_key()})
        self.payload = {"target_id": "T-01", "confidence": 0.87, "label": "victime é"}

    def test_valid_message_is_accepted(self):
        self.assertEqual(self.v.verify(sign(self.key, "ona", self.payload)), self.payload)

    def test_replay_is_rejected(self):
        msg = sign(self.key, "ona", self.payload)
        self.v.verify(msg)
        with self.assertRaisesRegex(SignatureError, "rejoué"):
            self.v.verify(msg)

    def test_tampered_data_is_rejected(self):
        env = json.loads(sign(self.key, "ona", self.payload))
        env["data"] = env["data"].replace("0.87", "0.10")
        with self.assertRaisesRegex(SignatureError, "signature invalide"):
            self.v.verify(json.dumps(env))

    def test_wrong_key_is_rejected(self):
        with self.assertRaisesRegex(SignatureError, "signature invalide"):
            self.v.verify(sign(Ed25519PrivateKey.generate(), "ona", self.payload))

    def test_unknown_sender_is_rejected(self):
        with self.assertRaisesRegex(SignatureError, "émetteur inconnu"):
            self.v.verify(sign(self.key, "cp", self.payload))

    def test_unsigned_and_old_messages_are_rejected(self):
        with self.assertRaisesRegex(SignatureError, "non signé"):
            self.v.verify(json.dumps(self.payload))
        msg = sign(self.key, "ona", self.payload)
        with self.assertRaisesRegex(SignatureError, "trop ancien"):
            self.v.verify(msg, now=time.time() + 3600)


if __name__ == "__main__":
    unittest.main()
