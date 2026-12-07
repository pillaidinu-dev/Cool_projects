# Using production PQC libraries

Never ship the code in `edu/`. Use one of these. ✅ means the example in this repo was run and
verified. 📄 means a reference snippet that wasn't executed here.

| Library | Languages | KEM | Signatures | Hybrid TLS | Example |
|---|---|---|---|---|---|
| **Go stdlib** (1.24+) | Go | ML-KEM-768/1024 | none in stdlib yet | `X25519MLKEM768` on by default | ✅ [`integrations/go`](../integrations/go) |
| **OpenSSL 3.5+** | C, CLI, anything linking libssl | ML-KEM | ML-DSA, SLH-DSA | `X25519MLKEM768` default | ✅ [`integrations/openssl`](../integrations/openssl/pqc_openssl.sh) |
| **liboqs** (Open Quantum Safe) | C, plus Python/Go/Java/Rust/.NET wrappers | ML-KEM, HQC, McEliece, ... | ML-DSA, SLH-DSA, Falcon, ... | via oqs-provider | ✅ [`integrations/python/liboqs_demo.py`](../integrations/python/liboqs_demo.py) |
| **pqcrypto** (PyPI) | Python (prebuilt wheels) | ML-KEM, HQC, McEliece | ML-DSA, SLH-DSA | none | ✅ [`integrations/python/pqcrypto_demo.py`](../integrations/python/pqcrypto_demo.py) |
| **Node.js** (built with OpenSSL 3.5+, e.g. current 22.x) | JS/TS | via OpenSSL | via OpenSSL | `X25519MLKEM768` offered by default | ✅ tested Node 22.23.5 TLS client (see AUDIT doc) |
| **BoringSSL** | C/C++ (Chrome, Android, Cloudflare) | ML-KEM | ML-DSA | `X25519MLKEM768` | 📄 below |
| AWS-LC | C (and Rust `aws-lc-rs`) | ML-KEM | ML-DSA | yes | none |
| Java (JDK 24+) / Bouncy Castle | Java/Kotlin | ML-KEM | ML-DSA (BC also SLH-DSA) | via JSSE / BCJSSE | none |
| RustCrypto `ml-kem`, `ml-dsa`; `rustls` | Rust | ML-KEM | ML-DSA | rustls: `X25519MLKEM768` | none |

**Choosing:**
- Go: the standard library already gives you PQ TLS for free on 1.24+. Make sure you don't
  override `CurvePreferences`.
- C/C++ servers: upgrade to OpenSSL 3.5 (an LTS release). nginx, HAProxy and Apache built on it
  negotiate `X25519MLKEM768` by default.
- Python: `pqcrypto` for no-compiler installs; `liboqs-python` for the widest algorithm coverage.
  For TLS, link Python against OpenSSL 3.5.
- Prefer FIPS-validated modules (AWS-LC, OpenSSL's FIPS provider, BoringCrypto) if you need
  compliance.

## Go (stdlib) ✅
```bash
cd integrations/go
go run . kem      # ML-KEM-768 via crypto/mlkem
go run . hybrid   # X25519 + ML-KEM-768 combined with HKDF
go run . tls      # TLS server that ONLY accepts X25519MLKEM768; a classical client is rejected
```

## OpenSSL 3.5+ ✅
```bash
OPENSSL=/path/to/openssl-3.5/bin/openssl integrations/openssl/pqc_openssl.sh
```
Covers ML-KEM encap/decap, ML-DSA and SLH-DSA signing, and a **fully** post-quantum TLS 1.3
handshake: an ML-DSA-65 certificate plus `X25519MLKEM768` key exchange.

Server config one-liners (OpenSSL 3.5 builds):
```nginx
ssl_ecdh_curve X25519MLKEM768:X25519:prime256v1;   # nginx
```
```
SSLOpenSSLConfCmd Groups X25519MLKEM768:X25519     # Apache
```

On OpenSSL 3.0–3.4, load the [oqs-provider](https://github.com/open-quantum-safe/oqs-provider)
to get the same algorithms.

## Python ✅
```bash
pip install -r integrations/python/requirements.txt   # liboqs-python builds liboqs on first use
python integrations/python/liboqs_demo.py
python integrations/python/pqcrypto_demo.py
```

## BoringSSL 📄
BoringSSL exposes ML-KEM and ML-DSA directly (`<openssl/mlkem.h>`, `<openssl/mldsa.h>`). Check
the headers for your revision, since BoringSSL doesn't promise API stability.

```c
#include <openssl/mlkem.h>
#include <openssl/ssl.h>

// Raw KEM
uint8_t ek[MLKEM768_PUBLIC_KEY_BYTES];
struct MLKEM768_private_key dk;
MLKEM768_generate_key(ek, /*optional_out_seed=*/NULL, &dk);

struct MLKEM768_public_key pub;
CBS cbs; CBS_init(&cbs, ek, sizeof(ek));
MLKEM768_parse_public_key(&pub, &cbs);
uint8_t ct[MLKEM768_CIPHERTEXT_BYTES], ss_sender[MLKEM_SHARED_SECRET_BYTES];
MLKEM768_encap(ct, ss_sender, &pub);

uint8_t ss_receiver[MLKEM_SHARED_SECRET_BYTES];
MLKEM768_decap(ss_receiver, ct, sizeof(ct), &dk);

// TLS: prefer the hybrid group
SSL_CTX_set1_groups_list(ctx, "X25519MLKEM768:X25519");
```

## Verifying what you actually negotiated
```bash
openssl s_client -connect example.com:443 -groups X25519MLKEM768 -brief </dev/null 2>&1 | grep group
```
Look for `Negotiated TLS1.3 group: X25519MLKEM768`. You need a 3.5+ client. Many large sites,
including those behind Cloudflare and Google, negotiate it already.
