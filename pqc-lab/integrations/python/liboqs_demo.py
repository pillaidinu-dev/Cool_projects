"""
Post-quantum crypto with liboqs (Open Quantum Safe), the most widely used
PQC library. Also used under the hood by the oqs-provider for OpenSSL.

    pip install -r requirements.txt
    python liboqs_demo.py
"""

import time

import oqs
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa, x25519
from cryptography.hazmat.primitives.kdf.hkdf import HKDF


def kem_demo(alg: str = "ML-KEM-768") -> None:
    print(f"--- {alg} (key encapsulation: replaces RSA-OAEP / ECDH) ---")
    with oqs.KeyEncapsulation(alg) as alice:
        ek = alice.generate_keypair()           # publish this
        with oqs.KeyEncapsulation(alg) as bob:
            ct, bob_key = bob.encap_secret(ek)  # send ct to Alice
        alice_key = alice.decap_secret(ct)
    print(f"public key {len(ek)}B, ciphertext {len(ct)}B, shared key match: {alice_key == bob_key}")


def sig_demo(alg: str) -> None:
    msg = b"release v2.0.0 sha256=..."
    with oqs.Signature(alg) as signer:
        pk = signer.generate_keypair()
        t0 = time.perf_counter()
        sig = signer.sign(msg)
        t_sign = (time.perf_counter() - t0) * 1000
    with oqs.Signature(alg) as verifier:
        ok = verifier.verify(msg, sig, pk)
        bad = verifier.verify(msg + b"!", sig, pk)
    print(f"{alg:24s} pk {len(pk):5d}B  sig {len(sig):5d}B  sign {t_sign:6.2f} ms  "
          f"valid={ok} tampered={bad}")


def hybrid_kem_demo() -> None:
    """X25519 + ML-KEM-768. The session is safe if either component holds."""
    print("--- hybrid X25519 + ML-KEM-768 ---")
    a_x = x25519.X25519PrivateKey.generate()
    a_ml = oqs.KeyEncapsulation("ML-KEM-768")
    a_ml_pk = a_ml.generate_keypair()

    b_x = x25519.X25519PrivateKey.generate()
    with oqs.KeyEncapsulation("ML-KEM-768") as b_ml:
        ct, ss_ml_b = b_ml.encap_secret(a_ml_pk)
    ss_x_b = b_x.exchange(a_x.public_key())

    ss_x_a = a_x.exchange(b_x.public_key())
    ss_ml_a = a_ml.decap_secret(ct)
    a_ml.free()

    def derive(ss_ml: bytes, ss_x: bytes) -> bytes:
        transcript = ct + b_x.public_key().public_bytes_raw() + a_ml_pk
        return HKDF(hashes.SHA256(), 32, salt=None,
                    info=b"pqc-lab hybrid v1" + transcript).derive(ss_ml + ss_x)

    print(f"session keys match: {derive(ss_ml_a, ss_x_a) == derive(ss_ml_b, ss_x_b)}")


def size_comparison() -> None:
    print("--- what you're replacing (classical, quantum-vulnerable) ---")
    rsa_key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    sig = rsa_key.sign(b"m", padding.PKCS1v15(), hashes.SHA256())
    pub = rsa_key.public_key().public_numbers().n.bit_length() // 8
    print(f"RSA-3072                 pk ~{pub:4d}B  sig {len(sig):5d}B")
    ec_key = ec.generate_private_key(ec.SECP256R1())
    sig = ec_key.sign(b"m", ec.ECDSA(hashes.SHA256()))
    print(f"ECDSA P-256              pk    64B  sig ~{len(sig):4d}B")


if __name__ == "__main__":
    print(f"liboqs {oqs.oqs_version()}\n")
    kem_demo()
    hybrid_kem_demo()
    print("--- signatures (replace RSA-PSS / ECDSA / Ed25519) ---")
    for alg in ("ML-DSA-44", "ML-DSA-65", "ML-DSA-87",
                "SLH_DSA_PURE_SHA2_128S", "SLH_DSA_PURE_SHA2_128F"):
        sig_demo(alg)
    size_comparison()
