"""
pqcrypto: a lightweight package with prebuilt wheels (wraps the Rust
`pqcrypto` crates / PQClean code). No compiler needed.

    pip install pqcrypto
    python pqcrypto_demo.py
"""

from pqcrypto.kem import ml_kem_768

pk, sk = ml_kem_768.keygen()
ct, sender_key = ml_kem_768.encaps(pk)
receiver_key = ml_kem_768.decaps(sk, ct)
print(f"ML-KEM-768 via pqcrypto: pk={len(pk)}B ct={len(ct)}B match={sender_key == receiver_key}")

from pqcrypto import InvalidSignatureError
from pqcrypto.sign import ml_dsa_65

vk, sk = ml_dsa_65.keygen()
sig = ml_dsa_65.sign(sk, b"hello")
ml_dsa_65.verify(vk, b"hello", sig)  # returns None on success, raises on failure
print(f"ML-DSA-65 via pqcrypto: sig={len(sig)}B, valid signature verified")
try:
    ml_dsa_65.verify(vk, b"hellO", sig)
except InvalidSignatureError:
    print("tampered message correctly rejected")
