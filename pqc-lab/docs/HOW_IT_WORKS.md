# How post-quantum cryptography works

## 1. Why RSA and elliptic curves fall

Every public-key algorithm in wide use today rests on one of two problems:

| Algorithm | Hard problem |
|---|---|
| RSA | Factoring `N = p·q` |
| Diffie-Hellman, DSA | Discrete log in `Z_p*` |
| ECDH, ECDSA, Ed25519, X25519 | Discrete log on an elliptic curve |

All three are instances of the **hidden subgroup problem over an abelian group**: they hide a
*period*. Take RSA. Pick `a`, and `f(x) = a^x mod N` repeats with some period `r`. Once you know
`r`, `gcd(a^(r/2) ± 1, N)` usually reveals `p` and `q`.

Classically, finding `r` takes sub-exponential time (the best is the number field sieve). A
quantum computer puts `x` in superposition, computes `a^x mod N` on all values at once, and
applies the **Quantum Fourier Transform**. Interference concentrates probability on multiples of
`2^t / r`, and one measurement plus continued fractions gives `r`. That's **Shor's algorithm**:
polynomial time, which makes it a complete break, not a weakening.
[`edu/shor_sim.py`](../edu/shor_sim.py) simulates it exactly and then breaks a toy RSA key.

**Bigger keys don't help.** Shor's cost grows roughly as `O(n³)` in the key size `n`. Doubling the
RSA key makes the attack about 8× more expensive, while making *your* operations slower by a
similar factor. The best published estimate for RSA-2048 is **under 1 million noisy physical
qubits for under a week** (Gidney, 2025). That's down from 20 million in 2019.

**Symmetric crypto mostly survives.** Grover's algorithm searches `2^k` keys in about `2^(k/2)`
steps, but the steps run strictly in sequence and are very expensive. AES-256 and SHA-256/384
are fine. AES-128 keeps a large practical margin, and NIST still approves it. Prefer AES-256 for
data that must stay secret for decades.

### "Harvest now, decrypt later"
An attacker can record encrypted traffic **today** and decrypt it once a quantum computer exists.
So **key exchange / encryption** is urgent for anything that must stay secret for years.
**Signatures** are less urgent: forging one needs the quantum computer *at the moment of attack*.
They still need migration before that day, and long-lived roots (CAs, firmware keys) need
it soonest.

## 2. The replacements (NIST standards, August 2024)

| Standard | Name (before) | Type | Hard problem | Replaces |
|---|---|---|---|---|
| **FIPS 203** | **ML-KEM** (Kyber) | Key encapsulation | Module-LWE (lattices) | RSA-OAEP, ECDH, DH |
| **FIPS 204** | **ML-DSA** (Dilithium) | Signature | Module-LWE / SIS (lattices) | RSA-PSS, ECDSA, Ed25519 |
| **FIPS 205** | **SLH-DSA** (SPHINCS+) | Signature | Hash functions only | Same; most conservative |
| FIPS 206 (draft) | **FN-DSA** (Falcon) | Signature | NTRU lattices | Same; smallest lattice signatures |
| (selected 2025) | **HQC** | Key encapsulation | Error-correcting codes | Backup to ML-KEM, different math |

### Sizes and what they cost (measured in this repo with liboqs / OpenSSL 3.5)

| | Public key | Ciphertext / signature | Notes |
|---|---|---|---|
| X25519 | 32 B | 32 B | classical |
| RSA-3072 | 384 B | 384 B | classical |
| **ML-KEM-768** | 1,184 B | 1,088 B | faster than X25519 on most CPUs |
| ECDSA P-256 | 64 B | ~71 B | classical |
| **ML-DSA-44 / 65 / 87** | 1,312 / 1,952 / 2,592 B | 2,420 / 3,309 / 4,627 B | fast signing and verify |
| **SLH-DSA-128s / 128f** | 32 B | 7,856 / 17,088 B | slow to sign (s ≈ 0.6 s); tiny keys |
| FN-DSA-512 | 897 B | ~666 B | compact, but needs floating point and is tricky to implement safely |

The main cost of PQC is **bytes on the wire**, not CPU time.

## 3. How ML-KEM works

The full commented implementation is [`edu/mlkem.py`](../edu/mlkem.py), which matches liboqs and
Go's `crypto/mlkem` byte for byte. Start with [`edu/lwe_toy.py`](../edu/lwe_toy.py) for the
intuition.

### Learning With Errors
Pick a random matrix `A` and a secret vector `s` with **small** entries. Publish
`(A, t = A·s + e)`, where `e` is a small random error.

- Without `e`, Gaussian elimination recovers `s` instantly (`lwe_toy.py` shows this).
- With `e`, recovering `s` means finding a short vector in a high-dimensional **lattice**. The best
  algorithms, classical *and* quantum, take exponential time. There's no periodic structure, so
  Shor's algorithm doesn't apply.

### Encrypting a bit
To encrypt to public key `(A, t)`, the sender picks a small random `y` and small errors `e1`, `e2`:

```
u = Aᵀ·y + e1
v = tᵀ·y + e2 + bit·⌊q/2⌋
```

The receiver computes `v − sᵀ·u = bit·⌊q/2⌋ + (eᵀy + e2 − sᵀe1)`. The noise term is small because
everything in it is small, so the result lands near `0` (bit 0) or near `q/2` (bit 1). Rounding
removes the noise.

### What makes it ML-KEM
- **Module lattices.** Entries are polynomials in `Z_3329[X]/(X²⁵⁶+1)`, not integers. A `k×k`
  matrix of polynomials (k = 2/3/4 for the 512/768/1024 sets) behaves like a 256k-dimensional
  lattice but is far more compact. `A` is expanded from a 32-byte seed with SHAKE-128, so it's
  never sent.
- **The NTT.** The Number-Theoretic Transform, an FFT over `Z_q` (q = 3329 was chosen to make it
  work), multiplies polynomials in `O(n log n)`.
- **Compression.** Ciphertext coefficients drop their low-order bits (10–11 bits for `u`, 4–5 for
  `v`). That adds a little noise and cuts size by roughly 3×.
- **Fujisaki–Okamoto transform.** The basic scheme is only secure against passive attackers. ML-KEM
  derives *all* encryption randomness from the message `m`. On decapsulation it re-encrypts and
  checks that the ciphertext matches exactly. On a mismatch it returns a pseudorandom key
  `J(z ‖ c)` instead of an error (**implicit rejection**), so tampering reveals nothing. This must
  be constant-time in real implementations; the Python here is not.

## 4. How ML-DSA works (signatures)

ML-DSA uses the same lattice machinery (q = 8,380,417) in a **Fiat–Shamir with aborts** scheme:

1. **Key:** public `t = A·s1 + s2` (s1, s2 small); secret `s1, s2`.
2. **Sign:** pick a random masking vector `y`, compute `w = A·y`, hash the message with the high
   bits of `w` into a sparse challenge `c` (a polynomial with ±1 entries), and output `z = y + c·s1`.
3. **Abort:** if any coefficient of `z` is large enough to leak information about `s1`, throw it
   away and restart (about 4–5 tries on average). This rejection sampling makes `z`'s
   distribution independent of the secret.
4. **Verify:** check that `z` is small and that hashing the high bits of `A·z − c·t` (with a
   small "hint" to fix rounding) reproduces `c`.

Its security rests on Module-LWE (key recovery) and Module-SIS (forging requires finding a short
vector in a lattice).

## 5. How SLH-DSA works (hash-based signatures)

SLH-DSA assumes **only** that the hash function is secure, which makes it the most conservative
choice:
- **One-time signatures (WOTS+):** to sign, reveal points partway along hash chains. Each key
  is safe to use once.
- **Few-time signatures (FORS):** sign the message digest with a set of Merkle trees of secrets.
- **A hypertree:** many layers of Merkle trees certify millions of one-time keys, all derived
  from one seed. Signing picks a leaf pseudorandomly, so you never track state (unlike LMS/XMSS).

The costs are large signatures (8–50 KB) and slow signing. It's a good fit for root CAs, firmware
signing and anything that must last decades.

## 6. Hybrids: belt and braces

The new schemes are young, and implementation bugs are a bigger risk than the math (Kyber
implementations have had timing leaks, such as "KyberSlash"). So for now we run **both**:

```
session_key = KDF( ss_mlkem ‖ ss_x25519 , transcript )
```

The attacker must break **both** to win. This is what `X25519MLKEM768` in TLS 1.3 does. Chrome,
Firefox, Cloudflare, Go 1.24+ and OpenSSL 3.5+ use it by default. OpenSSH 10 defaults to
`mlkem768x25519-sha256`. See [`integrations/go/main.go`](../integrations/go/main.go) for a
hybrid built from primitives, with the transcript bound into the KDF.
