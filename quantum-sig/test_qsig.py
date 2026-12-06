import unittest
from dataclasses import replace

from qsig import KeyPair, verify


class TestQsig(unittest.TestCase):
    def setUp(self):
        self.kp = KeyPair.generate(height=3, seed=b"\x07" * 32)

    def test_sign_and_verify_every_leaf(self):
        for i in range(8):
            msg = f"message {i}".encode()
            sig = self.kp.sign(msg)
            self.assertEqual(sig.leaf_index, i)
            self.assertTrue(verify(self.kp.public_key, msg, sig))

    def test_rejects_tampered_message(self):
        sig = self.kp.sign(b"pay alice 1")
        self.assertFalse(verify(self.kp.public_key, b"pay alice 2", sig))

    def test_rejects_wrong_public_key(self):
        other = KeyPair.generate(height=3, seed=b"\x08" * 32)
        sig = self.kp.sign(b"hi")
        self.assertFalse(verify(other.public_key, b"hi", sig))

    def test_rejects_forged_leaf_index(self):
        sig = self.kp.sign(b"hi")
        self.assertFalse(verify(self.kp.public_key, b"hi", replace(sig, leaf_index=1)))

    def test_rejects_tampered_revealed_secret(self):
        sig = self.kp.sign(b"hi")
        bad = list(sig.revealed)
        bad[0] = bytes(32)
        self.assertFalse(verify(self.kp.public_key, b"hi", replace(sig, revealed=bad)))

    def test_rejects_substituted_one_time_key(self):
        # An attacker can't swap in a Lamport key they control: it isn't in the tree.
        attacker = KeyPair.generate(height=3, seed=b"\x09" * 32)
        forged = attacker.sign(b"steal")
        forged = replace(forged, auth_path=self.kp.sign(b"x").auth_path)
        self.assertFalse(verify(self.kp.public_key, b"steal", forged))

    def test_key_exhaustion(self):
        for _ in range(8):
            self.kp.sign(b"m")
        with self.assertRaises(RuntimeError):
            self.kp.sign(b"one too many")


if __name__ == "__main__":
    unittest.main()
