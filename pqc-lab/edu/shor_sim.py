"""
Shor's algorithm, simulated: why a quantum computer breaks RSA.

RSA's security rests on factoring N = p*q being hard. Shor's insight:
factoring reduces to PERIOD FINDING, and a quantum computer finds periods
efficiently using the Quantum Fourier Transform (QFT).

    1. Pick random a coprime to N.
    2. The function f(x) = a^x mod N is periodic with some period r.
    3. [quantum] Find r.
    4. If r is even and a^(r/2) != -1 mod N, then gcd(a^(r/2) +- 1, N) are factors.

This script simulates step 3 EXACTLY: it computes the probability distribution
a real quantum computer's measurement would have after the QFT, samples from
it, and recovers r with continued fractions, as the real algorithm does.

The simulation costs exponential time and memory (it builds the full
2^t-element state vector), which is exactly why we need real quantum hardware
for large N. A quantum computer does the same thing in polynomial time.

Usage:  python shor_sim.py [N ...]      (default: 15 21 35 143, then a toy RSA break)
"""

from __future__ import annotations

import math
import random
import sys
from fractions import Fraction

import numpy as np


def measurement_distribution(a: int, N: int, t: int) -> np.ndarray:
    """Probability of measuring each value c in the t-qubit counting register.

    After modular exponentiation the joint state is  sum_x |x>|a^x mod N>.
    Measuring (or just ignoring) the second register leaves the first register
    in a uniform superposition over {x0, x0+r, x0+2r, ...}. Its QFT has sharp
    peaks near multiples of 2^t / r. We sum over every possible offset x0.
    """
    Qdim = 1 << t
    xs = np.arange(Qdim)
    values = np.array([pow(a, int(x), N) for x in xs])
    probs = np.zeros(Qdim)
    for v in np.unique(values):
        amp = (values == v).astype(complex) / math.sqrt(Qdim)
        # QFT == normalized inverse DFT (sign convention doesn't change |amp|^2)
        qft = np.fft.fft(amp) / math.sqrt(Qdim)
        probs += np.abs(qft) ** 2
    return probs / probs.sum()


def period_from_measurement(c: int, t: int, N: int) -> int:
    """c / 2^t ~= s / r. Continued fractions recover the denominator r."""
    return Fraction(c, 1 << t).limit_denominator(N).denominator


def shor_factor(N: int, rng: random.Random, verbose: bool = True) -> tuple[int, int]:
    if N % 2 == 0:
        return 2, N // 2
    t = 2 * N.bit_length()  # counting qubits: 2^t >= N^2 for reliable recovery
    attempt = 0
    while attempt < 30:
        a = rng.randrange(2, N - 1)
        if math.gcd(a, N) > 1:
            # A real implementation would just take this lucky factor. We skip it
            # so the demo always shows the quantum period-finding step.
            continue
        attempt += 1
        probs = measurement_distribution(a, N, t)
        c = int(np.random.default_rng(rng.randrange(1 << 30)).choice(len(probs), p=probs))
        r0 = period_from_measurement(c, t, N)
        # If c/2^t = s/r with gcd(s, r) > 1, we get a divisor of r. As in the
        # real algorithm, cheaply try small multiples before running again.
        r = next((k * r0 for k in range(1, 7) if pow(a, k * r0, N) == 1), r0)
        ok_period = pow(a, r, N) == 1
        if verbose:
            print(f"  run {attempt}: a={a}, {t} counting qubits, measured c={c}, "
                  f"c/2^{t} ~ {Fraction(c, 1 << t).limit_denominator(N)} -> period r={r}"
                  f"{'' if ok_period else '  (wrong, run again)'}")
        if not ok_period:
            continue
        if r % 2:
            if verbose:
                print("    period is odd, so it can't be split; pick another a")
            continue
        y = pow(a, r // 2, N)
        if y == N - 1:
            if verbose:
                print(f"    a^(r/2) = -1 mod N, a trivial split; pick another a")
            continue
        if verbose:
            print(f"    a^(r/2) mod N = {y};  gcd({y}-1, N) = {math.gcd(y - 1, N)}, "
                  f"gcd({y}+1, N) = {math.gcd(y + 1, N)}")
        p = math.gcd(y - 1, N)
        q = math.gcd(y + 1, N)
        for f in (p, q):
            if 1 < f < N:
                return f, N // f
    raise RuntimeError("no factor found (increase attempts)")


def toy_rsa_break(rng: random.Random) -> None:
    p, q = 11, 13
    N, e = p * q, 7
    phi = (p - 1) * (q - 1)
    d = pow(e, -1, phi)
    msg = 42
    ct = pow(msg, e, N)
    print(f"\nToy RSA: public key (N={N}, e={e}); ciphertext = {ct}")
    print("Attacker only knows N, e and the ciphertext. Running Shor...")
    fp, fq = shor_factor(N, rng)
    d_recovered = pow(e, -1, (fp - 1) * (fq - 1))
    print(f"  factors: {fp} x {fq}  ->  private exponent d = {d_recovered} (real d = {d})")
    print(f"  decrypted message: {pow(ct, d_recovered, N)} (original was {msg})")


def main() -> None:
    rng = random.Random(2026)
    targets = [int(x) for x in sys.argv[1:]] or [15, 21, 35, 143]
    for N in targets:
        print(f"Factoring N = {N}")
        f1, f2 = shor_factor(N, rng)
        print(f"  => {N} = {f1} x {f2}\n")
    if not sys.argv[1:]:
        toy_rsa_break(rng)
        print("\nScale: RSA-2048 needs a 4096-qubit counting register. Classically simulating\n"
              "that state vector would take 2^4096 amplitudes. A fault-tolerant quantum\n"
              "computer is estimated to need under 1 million noisy physical qubits and about a\n"
              "week (Gidney, 2025). No such machine exists yet. 'Harvest now, decrypt later'\n"
              "means data encrypted with RSA today can be stored and broken once one does.")


if __name__ == "__main__":
    main()
