"""
Educational, from-scratch implementation of ML-KEM (FIPS 203, a.k.a. Kyber).

    !!! NOT FOR PRODUCTION !!!
    - Pure Python, so it is slow and NOT constant-time (leaks timing).
    - No zeroization of secrets, no side-channel hardening.
    Use liboqs, OpenSSL 3.5+, BoringSSL, Go's crypto/mlkem, etc. for real systems.

What it IS good for: reading next to the standard. Every function names the
FIPS 203 algorithm number it implements, and the test suite checks it for
byte-for-byte interoperability with liboqs and Go's crypto/mlkem.

Big picture
-----------
ML-KEM is a Key Encapsulation Mechanism: Alice publishes an encapsulation key
`ek`; Bob runs Encaps(ek) -> (shared_key, ciphertext) and sends the ciphertext;
Alice runs Decaps(dk, ciphertext) -> the same shared_key.

Security comes from Module Learning-With-Errors (MLWE): given a random matrix A
and t = A*s + e (s, e small "noise" vectors of polynomials), recovering s is
believed hard for classical AND quantum computers. Unlike RSA, there is no
hidden periodic structure for Shor's algorithm to find.

All arithmetic is on polynomials in R_q = Z_q[X]/(X^256 + 1), q = 3329.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass

# --------------------------------------------------------------------------
# Parameters (FIPS 203, section 8, Table 2)
# --------------------------------------------------------------------------
N = 256
Q = 3329
ZETA = 17  # a primitive 256th root of unity mod q


@dataclass(frozen=True)
class Params:
    name: str
    k: int      # module rank: the matrix A is k x k polynomials
    eta1: int   # noise width for secret s and for y
    eta2: int   # noise width for e1, e2
    du: int     # bits per coefficient when compressing u
    dv: int     # bits per coefficient when compressing v

    @property
    def ek_len(self) -> int:
        return 384 * self.k + 32

    @property
    def dk_len(self) -> int:
        return 768 * self.k + 96

    @property
    def ct_len(self) -> int:
        return 32 * (self.du * self.k + self.dv)


ML_KEM_512 = Params("ML-KEM-512", k=2, eta1=3, eta2=2, du=10, dv=4)
ML_KEM_768 = Params("ML-KEM-768", k=3, eta1=2, eta2=2, du=10, dv=4)
ML_KEM_1024 = Params("ML-KEM-1024", k=4, eta1=2, eta2=2, du=11, dv=5)
ALL_PARAMS = (ML_KEM_512, ML_KEM_768, ML_KEM_1024)


# --------------------------------------------------------------------------
# Hash functions (FIPS 203, section 4.1)
# --------------------------------------------------------------------------
def H(s: bytes) -> bytes:
    return hashlib.sha3_256(s).digest()


def J(s: bytes) -> bytes:
    return hashlib.shake_256(s).digest(32)


def G(s: bytes) -> tuple[bytes, bytes]:
    d = hashlib.sha3_512(s).digest()
    return d[:32], d[32:]


def PRF(eta: int, s: bytes, b: int) -> bytes:
    return hashlib.shake_256(s + bytes([b])).digest(64 * eta)


# --------------------------------------------------------------------------
# Bit/byte encoding, compression (FIPS 203, section 4.2.1)
# --------------------------------------------------------------------------
def byte_encode(d: int, f: list[int]) -> bytes:
    """Algorithm 5: pack 256 d-bit integers, little-endian bit order."""
    acc = 0
    for i, a in enumerate(f):
        acc |= (a & ((1 << d) - 1)) << (i * d)
    return acc.to_bytes(32 * d, "little")


def byte_decode(d: int, b: bytes) -> list[int]:
    """Algorithm 6: inverse of byte_encode. For d = 12, reduces mod q."""
    acc = int.from_bytes(b, "little")
    m = Q if d == 12 else (1 << d)
    mask = (1 << d) - 1
    return [((acc >> (i * d)) & mask) % m for i in range(N)]


def compress(d: int, x: int) -> int:
    """round((2^d / q) * x) mod 2^d -- lossy, drops low-order "noise" bits."""
    return (((x << d) + Q // 2) // Q) & ((1 << d) - 1)


def decompress(d: int, y: int) -> int:
    """round((q / 2^d) * y)."""
    return (y * Q + (1 << (d - 1))) >> d


# --------------------------------------------------------------------------
# Number-Theoretic Transform (FIPS 203, section 4.3)
#
# The NTT is an FFT over Z_q. It turns slow O(n^2) polynomial multiplication
# into fast pointwise products. Because X^256 + 1 only splits into 128
# quadratic factors mod 3329, "pointwise" means 128 small 2-coefficient products.
# --------------------------------------------------------------------------
def bitrev7(i: int) -> int:
    return int(f"{i:07b}"[::-1], 2)


ZETAS = [pow(ZETA, bitrev7(i), Q) for i in range(128)]
GAMMAS = [pow(ZETA, 2 * bitrev7(i) + 1, Q) for i in range(128)]


def ntt(f: list[int]) -> list[int]:
    """Algorithm 9."""
    f = list(f)
    i = 1
    length = 128
    while length >= 2:
        for start in range(0, N, 2 * length):
            zeta = ZETAS[i]
            i += 1
            for j in range(start, start + length):
                t = zeta * f[j + length] % Q
                f[j + length] = (f[j] - t) % Q
                f[j] = (f[j] + t) % Q
        length //= 2
    return f


def ntt_inv(f: list[int]) -> list[int]:
    """Algorithm 10."""
    f = list(f)
    i = 127
    length = 2
    while length <= 128:
        for start in range(0, N, 2 * length):
            zeta = ZETAS[i]
            i -= 1
            for j in range(start, start + length):
                t = f[j]
                f[j] = (t + f[j + length]) % Q
                f[j + length] = zeta * (f[j + length] - t) % Q
        length *= 2
    return [x * 3303 % Q for x in f]  # 3303 = 128^-1 mod q


def multiply_ntts(f: list[int], g: list[int]) -> list[int]:
    """Algorithms 11 + 12: multiply two polynomials in the NTT domain."""
    h = [0] * N
    for i in range(128):
        a0, a1 = f[2 * i], f[2 * i + 1]
        b0, b1 = g[2 * i], g[2 * i + 1]
        h[2 * i] = (a0 * b0 + a1 * b1 * GAMMAS[i]) % Q
        h[2 * i + 1] = (a0 * b1 + a1 * b0) % Q
    return h


def poly_add(f: list[int], g: list[int]) -> list[int]:
    return [(a + b) % Q for a, b in zip(f, g)]


def poly_sub(f: list[int], g: list[int]) -> list[int]:
    return [(a - b) % Q for a, b in zip(f, g)]


# --------------------------------------------------------------------------
# Sampling (FIPS 203, section 4.2.2)
# --------------------------------------------------------------------------
def sample_ntt(seed: bytes) -> list[int]:
    """Algorithm 7: uniform polynomial (already in NTT form) via rejection
    sampling from a SHAKE128 stream. Used to expand the public matrix A from
    a 32-byte seed rho, so A never has to be transmitted."""
    out: list[int] = []
    stream_len = 840  # enough almost always; grow if rejection is unlucky
    while True:
        buf = hashlib.shake_128(seed).digest(stream_len)
        out = []
        for pos in range(0, stream_len - 2, 3):
            c0, c1, c2 = buf[pos], buf[pos + 1], buf[pos + 2]
            d1 = c0 + 256 * (c1 & 0x0F)
            d2 = (c1 >> 4) + 16 * c2
            if d1 < Q:
                out.append(d1)
            if d2 < Q and len(out) < N:
                out.append(d2)
            if len(out) >= N:
                return out[:N]
        stream_len *= 2


def sample_poly_cbd(eta: int, b: bytes) -> list[int]:
    """Algorithm 8: centered binomial distribution -> small coefficients in
    [-eta, eta]. This is the "error" in Learning-With-Errors."""
    bits = int.from_bytes(b, "little")
    f = []
    for i in range(N):
        x = sum((bits >> (2 * i * eta + j)) & 1 for j in range(eta))
        y = sum((bits >> (2 * i * eta + eta + j)) & 1 for j in range(eta))
        f.append((x - y) % Q)
    return f


def gen_matrix(rho: bytes, k: int, transpose: bool = False) -> list[list[list[int]]]:
    """A_hat[i][j] = SampleNTT(rho || j || i)."""
    A = [[sample_ntt(rho + bytes([j, i])) for j in range(k)] for i in range(k)]
    if transpose:
        A = [[A[j][i] for j in range(k)] for i in range(k)]
    return A


# --------------------------------------------------------------------------
# K-PKE: the underlying (CPA-secure) public-key encryption scheme
# --------------------------------------------------------------------------
def kpke_keygen(p: Params, d: bytes) -> tuple[bytes, bytes]:
    """Algorithm 13.  Public key: t = A*s + e.   Secret key: s."""
    rho, sigma = G(d + bytes([p.k]))
    A = gen_matrix(rho, p.k)
    nonce = 0
    s = []
    for _ in range(p.k):
        s.append(sample_poly_cbd(p.eta1, PRF(p.eta1, sigma, nonce)))
        nonce += 1
    e = []
    for _ in range(p.k):
        e.append(sample_poly_cbd(p.eta1, PRF(p.eta1, sigma, nonce)))
        nonce += 1
    s_hat = [ntt(x) for x in s]
    e_hat = [ntt(x) for x in e]
    t_hat = []
    for i in range(p.k):
        acc = e_hat[i]
        for j in range(p.k):
            acc = poly_add(acc, multiply_ntts(A[i][j], s_hat[j]))
        t_hat.append(acc)
    ek = b"".join(byte_encode(12, x) for x in t_hat) + rho
    dk = b"".join(byte_encode(12, x) for x in s_hat)
    return ek, dk


def kpke_encrypt(p: Params, ek: bytes, m: bytes, r: bytes) -> bytes:
    """Algorithm 14.
        u = A^T y + e1                     (a fresh LWE sample)
        v = t^T y + e2 + round(q/2) * m    (the message hidden under noise)
    """
    t_hat = [byte_decode(12, ek[384 * i: 384 * (i + 1)]) for i in range(p.k)]
    rho = ek[384 * p.k:]
    AT = gen_matrix(rho, p.k, transpose=True)
    nonce = 0
    y = []
    for _ in range(p.k):
        y.append(sample_poly_cbd(p.eta1, PRF(p.eta1, r, nonce)))
        nonce += 1
    e1 = []
    for _ in range(p.k):
        e1.append(sample_poly_cbd(p.eta2, PRF(p.eta2, r, nonce)))
        nonce += 1
    e2 = sample_poly_cbd(p.eta2, PRF(p.eta2, r, nonce))
    y_hat = [ntt(x) for x in y]

    u = []
    for i in range(p.k):
        acc = [0] * N
        for j in range(p.k):
            acc = poly_add(acc, multiply_ntts(AT[i][j], y_hat[j]))
        u.append(poly_add(ntt_inv(acc), e1[i]))

    mu = [decompress(1, bit) for bit in byte_decode(1, m)]
    acc = [0] * N
    for i in range(p.k):
        acc = poly_add(acc, multiply_ntts(t_hat[i], y_hat[i]))
    v = poly_add(poly_add(ntt_inv(acc), e2), mu)

    c1 = b"".join(byte_encode(p.du, [compress(p.du, c) for c in poly]) for poly in u)
    c2 = byte_encode(p.dv, [compress(p.dv, c) for c in v])
    return c1 + c2


def kpke_decrypt(p: Params, dk: bytes, c: bytes) -> bytes:
    """Algorithm 15.  w = v - s^T u = (round(q/2) * m) + small noise.
    Each coefficient is near 0 (bit 0) or near q/2 (bit 1); rounding removes noise."""
    c1_len = 32 * p.du * p.k
    u = [[decompress(p.du, x) for x in byte_decode(p.du, c[32 * p.du * i: 32 * p.du * (i + 1)])]
         for i in range(p.k)]
    v = [decompress(p.dv, x) for x in byte_decode(p.dv, c[c1_len:])]
    s_hat = [byte_decode(12, dk[384 * i: 384 * (i + 1)]) for i in range(p.k)]
    acc = [0] * N
    for i in range(p.k):
        acc = poly_add(acc, multiply_ntts(s_hat[i], ntt(u[i])))
    w = poly_sub(v, ntt_inv(acc))
    return byte_encode(1, [compress(1, x) for x in w])


# --------------------------------------------------------------------------
# ML-KEM: Fujisaki-Okamoto transform makes K-PKE secure against chosen-ciphertext
# attacks (the decapsulator re-encrypts and checks the ciphertext).
# --------------------------------------------------------------------------
def keygen_internal(p: Params, d: bytes, z: bytes) -> tuple[bytes, bytes]:
    """Algorithm 16."""
    ek, dk_pke = kpke_keygen(p, d)
    dk = dk_pke + ek + H(ek) + z
    return ek, dk


def encaps_internal(p: Params, ek: bytes, m: bytes) -> tuple[bytes, bytes]:
    """Algorithm 17. Returns (shared_key, ciphertext)."""
    K, r = G(m + H(ek))
    c = kpke_encrypt(p, ek, m, r)
    return K, c


def decaps_internal(p: Params, dk: bytes, c: bytes) -> bytes:
    """Algorithm 18. On a tampered ciphertext it returns a pseudorandom key
    ("implicit rejection") rather than an error, so attackers learn nothing."""
    k = p.k
    dk_pke = dk[: 384 * k]
    ek = dk[384 * k: 768 * k + 32]
    h = dk[768 * k + 32: 768 * k + 64]
    z = dk[768 * k + 64:]
    m2 = kpke_decrypt(p, dk_pke, c)
    K2, r2 = G(m2 + h)
    K_bar = J(z + c)
    c2 = kpke_encrypt(p, ek, m2, r2)
    # Production code MUST make this comparison and selection constant-time.
    return K2 if c == c2 else K_bar


# --------------------------------------------------------------------------
# Public API (FIPS 203, section 7) with input checks
# --------------------------------------------------------------------------
def keygen(p: Params = ML_KEM_768, seed: bytes | None = None) -> tuple[bytes, bytes]:
    """Algorithm 19. `seed` (64 bytes = d || z) is optional, for reproducibility;
    it is the same seed format Go's mlkem.NewDecapsulationKey768 accepts."""
    if seed is None:
        seed = os.urandom(64)
    if len(seed) != 64:
        raise ValueError("seed must be 64 bytes (d || z)")
    return keygen_internal(p, seed[:32], seed[32:])


def check_encaps_key(p: Params, ek: bytes) -> None:
    """FIPS 203 section 7.2 input checks on an encapsulation key: the length,
    and the modulus check (every 12-bit coefficient must already be < q)."""
    if len(ek) != p.ek_len:
        raise ValueError("bad encapsulation key length")
    for i in range(p.k):
        chunk = ek[384 * i: 384 * (i + 1)]
        if byte_encode(12, byte_decode(12, chunk)) != chunk:
            raise ValueError("encapsulation key failed modulus check")


def check_decaps_key(p: Params, dk: bytes) -> None:
    """FIPS 203 section 7.3 input checks on a decapsulation key: the length,
    and the hash check (the stored H(ek) must match the embedded ek)."""
    if len(dk) != p.dk_len:
        raise ValueError("bad decapsulation key length")
    k = p.k
    if H(dk[384 * k: 768 * k + 32]) != dk[768 * k + 32: 768 * k + 64]:
        raise ValueError("decapsulation key failed hash check")


def encaps(p: Params, ek: bytes, m: bytes | None = None) -> tuple[bytes, bytes]:
    """Algorithm 20. Returns (shared_key, ciphertext)."""
    check_encaps_key(p, ek)
    if m is None:
        m = os.urandom(32)
    return encaps_internal(p, ek, m)


def decaps(p: Params, dk: bytes, c: bytes) -> bytes:
    """Algorithm 21."""
    if len(c) != p.ct_len:
        raise ValueError("bad ciphertext length")
    check_decaps_key(p, dk)
    return decaps_internal(p, dk, c)


if __name__ == "__main__":
    import time

    for params in ALL_PARAMS:
        t0 = time.perf_counter()
        ek, dk = keygen(params)
        key_b, ct = encaps(params, ek)
        key_a = decaps(params, dk, ct)
        ms = (time.perf_counter() - t0) * 1000
        assert key_a == key_b
        print(f"{params.name:12s} ek={len(ek):5d}B dk={len(dk):5d}B ct={len(ct):5d}B "
              f"shared={key_a.hex()[:16]}...  ok  ({ms:.0f} ms in pure Python)")
