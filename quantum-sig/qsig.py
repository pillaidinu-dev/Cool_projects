"""
qsig — a teaching implementation of a hash-based, quantum-resistant signature.

Scheme: Lamport one-time signatures (OTS) combined with a Merkle tree, so that
one small public key (the Merkle root, 32 bytes) can sign up to 2**height
messages. It is a simplified relative of XMSS (RFC 8391) and SPHINCS+ / SLH-DSA
(NIST FIPS 205).

Why it resists quantum attacks: its security rests only on SHA-256 being
preimage- and collision-resistant. Shor's algorithm, which breaks the elliptic-
curve signatures Bitcoin uses today, does not apply to hash functions. Grover's
algorithm only gives a square-root speed-up, so 256-bit hashes keep ~128-bit
security against a quantum attacker.

NOT FOR REAL FUNDS. This is unaudited and educational. Real systems should use
standardized, reviewed implementations (ML-DSA / FIPS 204, SLH-DSA / FIPS 205).

Important property: the key is STATEFUL. Every leaf (one-time key) must be used
at most once; reusing a leaf leaks secret material and enables forgeries.
"""

from __future__ import annotations

import hashlib
import hmac
import os
from dataclasses import dataclass, field

N = 32                # hash output size in bytes (SHA-256)
MSG_BITS = 256        # we sign the 256-bit digest of the message


def H(*parts: bytes) -> bytes:
    h = hashlib.sha256()
    for p in parts:
        h.update(p)
    return h.digest()


def _bits(digest: bytes):
    for byte in digest:
        for i in range(7, -1, -1):
            yield (byte >> i) & 1


# ---------------------------------------------------------------------------
# Lamport one-time signature
# ---------------------------------------------------------------------------

def _lamport_secret(seed: bytes, leaf: int) -> list[tuple[bytes, bytes]]:
    """Derive the 256 secret pairs for one leaf deterministically from a seed."""
    out = []
    for i in range(MSG_BITS):
        s0 = hmac.new(seed, b"L" + leaf.to_bytes(4, "big") + i.to_bytes(2, "big") + b"\x00", hashlib.sha256).digest()
        s1 = hmac.new(seed, b"L" + leaf.to_bytes(4, "big") + i.to_bytes(2, "big") + b"\x01", hashlib.sha256).digest()
        out.append((s0, s1))
    return out


def _lamport_public(secret: list[tuple[bytes, bytes]]) -> list[tuple[bytes, bytes]]:
    return [(H(a), H(b)) for a, b in secret]


def _compress_pk(pk: list[tuple[bytes, bytes]]) -> bytes:
    return H(*(a + b for a, b in pk))


def _lamport_sign(secret, digest: bytes) -> list[bytes]:
    return [pair[bit] for pair, bit in zip(secret, _bits(digest))]


# ---------------------------------------------------------------------------
# Merkle tree over the one-time public keys
# ---------------------------------------------------------------------------

def _build_tree(leaves: list[bytes]) -> list[list[bytes]]:
    levels = [leaves]
    while len(levels[-1]) > 1:
        prev = levels[-1]
        levels.append([H(b"\x01", prev[i], prev[i + 1]) for i in range(0, len(prev), 2)])
    return levels


def _auth_path(levels: list[list[bytes]], index: int) -> list[bytes]:
    path = []
    for level in levels[:-1]:
        path.append(level[index ^ 1])
        index //= 2
    return path


@dataclass
class Signature:
    leaf_index: int
    revealed: list[bytes]                  # 256 revealed Lamport secrets
    ots_public: list[tuple[bytes, bytes]]  # full Lamport public key of the leaf
    auth_path: list[bytes]                 # sibling hashes up to the root

    def size_bytes(self) -> int:
        return 4 + len(self.revealed) * N + len(self.ots_public) * 2 * N + len(self.auth_path) * N


@dataclass
class KeyPair:
    height: int
    seed: bytes
    root: bytes
    _levels: list[list[bytes]] = field(repr=False)
    next_leaf: int = 0

    @classmethod
    def generate(cls, height: int = 4, seed: bytes | None = None) -> "KeyPair":
        seed = seed or os.urandom(N)
        leaves = [
            H(b"\x00", _compress_pk(_lamport_public(_lamport_secret(seed, i))))
            for i in range(2 ** height)
        ]
        levels = _build_tree(leaves)
        return cls(height=height, seed=seed, root=levels[-1][0], _levels=levels)

    @property
    def public_key(self) -> bytes:
        return self.root

    @property
    def remaining(self) -> int:
        return 2 ** self.height - self.next_leaf

    def sign(self, message: bytes) -> Signature:
        if self.next_leaf >= 2 ** self.height:
            raise RuntimeError("key exhausted: every one-time key has been used")
        leaf = self.next_leaf
        self.next_leaf += 1  # advance state BEFORE releasing the signature
        secret = _lamport_secret(self.seed, leaf)
        digest = H(b"msg", self.root, leaf.to_bytes(4, "big"), message)
        return Signature(
            leaf_index=leaf,
            revealed=_lamport_sign(secret, digest),
            ots_public=_lamport_public(secret),
            auth_path=_auth_path(self._levels, leaf),
        )


def verify(public_key: bytes, message: bytes, sig: Signature) -> bool:
    if len(sig.revealed) != MSG_BITS or len(sig.ots_public) != MSG_BITS:
        return False
    digest = H(b"msg", public_key, sig.leaf_index.to_bytes(4, "big"), message)

    # 1. Each revealed secret must hash to the public half selected by the bit.
    for revealed, pair, bit in zip(sig.revealed, sig.ots_public, _bits(digest)):
        if not hmac.compare_digest(H(revealed), pair[bit]):
            return False

    # 2. The one-time public key must be a leaf of the tree with this root.
    node = H(b"\x00", _compress_pk(sig.ots_public))
    index = sig.leaf_index
    for sibling in sig.auth_path:
        node = H(b"\x01", node, sibling) if index % 2 == 0 else H(b"\x01", sibling, node)
        index //= 2
    return index == 0 and hmac.compare_digest(node, public_key)


if __name__ == "__main__":
    kp = KeyPair.generate(height=4)
    print(f"public key (Merkle root): {kp.public_key.hex()}")
    print(f"signatures available:     {kp.remaining}")

    msg = b"send 0.5 BTC to bc1q..."
    sig = kp.sign(msg)
    print(f"signature size:           {sig.size_bytes():,} bytes (ECDSA is ~72)")
    print(f"valid signature:          {verify(kp.public_key, msg, sig)}")
    print(f"tampered message:         {verify(kp.public_key, b'send 50 BTC to attacker', sig)}")
    print(f"signatures left:          {kp.remaining}")
