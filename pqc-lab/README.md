# PQC Lab: moving beyond RSA before quantum computers do

A hands-on kit for post-quantum cryptography: **understand** why RSA breaks, **build** ML-KEM from
the standard, **use** production libraries, **plan** a migration, and **audit** a codebase.

> **There's no such thing as "quantum-resistant RSA".** Shor's algorithm factors in polynomial
> time, so bigger keys don't help. The fix is to replace RSA and elliptic curves with the NIST
> post-quantum standards (ML-KEM, ML-DSA, SLH-DSA), deployed as hybrids with classical crypto
> during the transition.

```
pqc-lab/
├── docs/
│   ├── HOW_IT_WORKS.md            Shor's algorithm, LWE, ML-KEM, ML-DSA, SLH-DSA, hybrids
│   ├── LIBRARIES.md               Go, OpenSSL 3.5, liboqs, pqcrypto, BoringSSL, and how to choose
│   ├── MIGRATION.md               Phased plan: inventory → prioritize → hybrid KEX → signatures
│   └── AUDIT-cool_projects.md     This repo's own quantum-readiness audit
├── edu/                           Educational code (NOT for production)
│   ├── shor_sim.py                Simulated Shor's algorithm; factors N and breaks a toy RSA key
│   ├── lwe_toy.py                 Learning-With-Errors: why the noise makes it hard
│   └── mlkem.py                   Full ML-KEM-512/768/1024 (FIPS 203) in pure Python
├── integrations/
│   ├── go/                        crypto/mlkem, hybrid X25519+ML-KEM, PQ-only TLS server
│   ├── openssl/pqc_openssl.sh     ML-KEM, ML-DSA, SLH-DSA, fully post-quantum TLS 1.3
│   └── python/                    liboqs and pqcrypto examples, hybrid KEM
├── audit/pqscan.py                Scanner for quantum-vulnerable crypto (text/JSON/Markdown/SARIF)
└── tests/                         Interop and scanner tests
```

## Quick start

```bash
cd pqc-lab
pip install numpy pytest
```

```bash
python edu/shor_sim.py          # watch RSA fall to (simulated) period finding
```

```bash
python edu/lwe_toy.py           # see why lattice problems resist it
```

```bash
python edu/mlkem.py             # ML-KEM key exchange, all three security levels
```

```bash
cd integrations/go && go run . tls    # needs Go 1.24+
```

```bash
python audit/pqscan.py /path/to/your/repo --format md --out audit.md
```

## The educational ML-KEM is verified, not just self-consistent

`edu/mlkem.py` follows FIPS 203 algorithm by algorithm. It passes **all 241 of NIST's official
ACVP known-answer vectors** for ML-KEM: key generation, encapsulation, decapsulation (including
tampered ciphertexts) and the key validity checks, at all three security levels. The vectors
and their source are in [`tests/vectors/`](tests/vectors/README.md).

The test suite also checks that it is **byte-for-byte identical** to two independent production
implementations:

- **liboqs**: identical keys from the same seed for all three parameter sets; ciphertexts and
  shared secrets interoperate in both directions; matching implicit-rejection keys on tampered
  ciphertexts.
- **Go's `crypto/mlkem`**: identical ML-KEM-768 keys from the same seed; encapsulation and
  decapsulation interoperate both ways.

It is still **not safe for real use**: pure Python is not constant-time and leaks secrets
through timing.

## Tests

```bash
pip install pytest numpy cryptography liboqs-python   # liboqs is optional: its tests skip if absent
```

```bash
python -m pytest -q tests                             # Go interop runs if Go 1.24+ is on PATH
```

## The audit scanner

```bash
python audit/pqscan.py . --exclude pqc-lab                    # human-readable
```

```bash
python audit/pqscan.py . --format sarif --out pqscan.sarif   # GitHub code scanning
```

```bash
python audit/pqscan.py . --fail-on high                       # CI gate (exit 1 on findings)
```

It detects RSA/ECDSA/ECDH/DH/Ed25519/X25519 in Python, JS/TS, Go, Java/Kotlin, C/C++, Rust, C#,
Ruby and PHP. It identifies key types in committed certificates and keys, and flags asymmetric
JWT algorithms, TLS/SSH configs without a PQ hybrid, classical-crypto dependencies and weak
hashes. It recognizes PQC already in use, and treats X25519 next to ML-KEM as the correct
classical half of a hybrid.

It's a pattern scanner: use it to triage, then confirm by reading the code. Suppress a line with
`pqscan: ignore`, or a file with `pqscan: ignore-file`. The scanner has no dependencies;
`cryptography`, if installed, lets it identify the key types inside certificates.

## License

Apache License 2.0, as for the rest of this repository. See [`LICENSE`](../LICENSE).
