"""
Learning With Errors (LWE) in ~100 lines: the hard problem behind ML-KEM and ML-DSA.

This is Regev's 2005 encryption scheme with toy-sized parameters, the
ancestor of ML-KEM. ML-KEM replaces integer vectors with polynomials (the
"Module" in Module-LWE), which shrinks keys and speeds everything up, but the
idea is the same.

Part 1 shows why noise is essential: WITHOUT the error term, the secret falls
to high-school Gaussian elimination. WITH it, elimination amplifies the
noise into garbage, and the best known attacks (lattice reduction) take
exponential time even on a quantum computer.

Part 2 encrypts and decrypts bits, showing how the receiver "rounds away" the noise.

Toy parameters, NOT secure. Run:  python lwe_toy.py
"""

from __future__ import annotations

import random

Q = 3329        # same modulus as ML-KEM
n = 8           # secret dimension (ML-KEM-768 is effectively 3 x 256 = 768)
m = 16          # number of public samples
rng = random.Random(7)


def small() -> int:
    """Noise in {-2..2}, like ML-KEM's centered binomial with eta=2."""
    return sum(rng.randrange(2) for _ in range(2)) - sum(rng.randrange(2) for _ in range(2))


def solve_mod_q(A: list[list[int]], b: list[int]) -> list[int] | None:
    """Solve A s = b (mod Q) by Gaussian elimination using the first n rows."""
    M = [row[:] + [bi] for row, bi in zip(A[:n], b[:n])]
    for col in range(n):
        pivot = next((r for r in range(col, n) if M[r][col] % Q), None)
        if pivot is None:
            return None
        M[col], M[pivot] = M[pivot], M[col]
        inv = pow(M[col][col], -1, Q)
        M[col] = [x * inv % Q for x in M[col]]
        for r in range(n):
            if r != col and M[r][col]:
                f = M[r][col]
                M[r] = [(x - f * y) % Q for x, y in zip(M[r], M[col])]
    return [M[i][n] for i in range(n)]


def centered(x: int) -> int:
    x %= Q
    return x - Q if x > Q // 2 else x


def main() -> None:
    s = [rng.randrange(Q) for _ in range(n)]
    A = [[rng.randrange(Q) for _ in range(n)] for _ in range(m)]
    e = [small() for _ in range(m)]

    print("== Part 1: why the 'errors' matter ==")
    print(f"secret s           = {s}")
    b_clean = [sum(a * x for a, x in zip(row, s)) % Q for row in A]
    print(f"no noise, solved s = {solve_mod_q(A, b_clean)}   <- trivially broken")
    b_noisy = [(bc + ei) % Q for bc, ei in zip(b_clean, e)]
    print(f"noise e            = {e}")
    print(f"with noise, solve  = {solve_mod_q(A, b_noisy)}   <- garbage: elimination amplifies noise")

    print("\n== Part 2: Regev encryption (public key = (A, b = A s + e)) ==")
    msg = [1, 0, 1, 1, 0, 0, 1, 0]
    decoded = []
    for bit in msg:
        # Encrypt: sum a random subset of public samples, add bit * Q/2.
        subset = [i for i in range(m) if rng.randrange(2)]
        u = [sum(A[i][j] for i in subset) % Q for j in range(n)]
        v = (sum(b_noisy[i] for i in subset) + bit * (Q // 2)) % Q
        # Decrypt: v - <u, s> = bit*Q/2 + (sum of small errors). Round to 0 or Q/2.
        w = centered(v - sum(uj * sj for uj, sj in zip(u, s)))
        out = 1 if abs(w) > Q // 4 else 0
        decoded.append(out)
        print(f"bit {bit}: v - <u,s> = {w:6d}  (near {'+-Q/2' if out else '0':>5}) -> {out}")
    assert decoded == msg
    print(f"message {msg} recovered correctly")
    print("\nNo periodic structure here, so Shor's algorithm doesn't apply. The best known\n"
          "quantum attacks give only small speedups on lattice problems.")


if __name__ == "__main__":
    main()
