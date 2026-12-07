# Migrating away from RSA and ECC: a practical plan

A playbook for one organization or codebase. Adjust the phases to how long your data must stay
secret. One rule of thumb (Mosca's inequality): **if shelf-life of the data + migration time >
time until a cryptographically relevant quantum computer, you're already late.**

## Deadlines that matter

| Source | What it says |
|---|---|
| NIST IR 8547 (draft) | Quantum-vulnerable algorithms at 112-bit security (e.g. RSA-2048) **deprecated after 2030**; all RSA/ECC **disallowed after 2035** |
| NSA CNSA 2.0 (US national security systems) | Prefer PQ for software/firmware signing and networking **now**; exclusively PQ for most categories by **2030–2033**; complete by **2035** |
| EU coordinated roadmap (2025) | Start by 2026; high-risk systems migrated by **2030**; as many as feasible by 2035 |
| Browsers / CDNs / OpenSSH | Hybrid PQ key exchange is **already default**. Your clients are ready before your servers are. |

## Phase 0: Ownership (week 1)
- Name an owner. Crypto migration crosses teams: platform, security, app, vendors and PKI.
- Set a policy: *"New systems use hybrid PQ key exchange; no new RSA/ECC-only designs after
  <date>."*

## Phase 1: Inventory (weeks 1–4)
You can't migrate what you can't find. Build a **cryptographic bill of materials (CBOM)**.

1. **Code:** run the scanner in this repo across every repo, and keep the JSON:
   ```bash
   python pqc-lab/audit/pqscan.py path/to/repo --format json --out cbom-repo.json
   python pqc-lab/audit/pqscan.py path/to/repo --format sarif --out pqscan.sarif   # GitHub code scanning
   ```
2. **Network:** scan endpoints for TLS groups and certificate key types (use
   `openssl s_client -brief`, `testssl.sh` or `sslyze`). Record which already negotiate
   `X25519MLKEM768`.
3. **Keys and certs:** export from your CA, KMS/HSM, cloud secret stores, SSH `authorized_keys`,
   code-signing and package-signing keys, and JWT signing keys.
4. **Vendors and dependencies:** SaaS, VPNs, load balancers, HSMs, IoT firmware. Ask each for its
   PQC roadmap in writing.

For each item, record: algorithm, purpose (key exchange / encryption / signature), data
shelf-life, who owns it, and whether it's crypto you control or crypto inside a vendor product.

## Phase 2: Prioritize
Score each item by **data shelf-life × exposure**, then bucket it:

| Priority | Examples | Why |
|---|---|---|
| **P0: harvestable confidentiality** | External TLS, VPNs, service-to-service traffic carrying long-lived secrets (health, financial, legal, IP), RSA/ECDH-wrapped backups | Can be recorded today and decrypted later |
| **P1: long-lived trust anchors** | Root/intermediate CAs, firmware and code signing, package signing, secure boot | Takes years to roll out; hardware may not be updatable |
| **P2: authentication** | User TLS certs, SSH host/user keys, JWT RS256/ES256, document signing | Only breakable once a quantum computer exists, so less urgent |
| **P3: short-lived / low value** | Ephemeral internal tooling | Fix when you touch it |

## Phase 3: Crypto-agility (in parallel)
Make the next swap cheap:
- Route all crypto through **one internal wrapper or service**; no algorithm names hard-coded
  in business logic.
- Version every ciphertext/signature format (`alg` field plus key IDs).
- Use KMS/HSM key IDs, not raw keys, in application config.
- Budget for size: ML-KEM adds ~2.2 KB to a TLS handshake. ML-DSA signatures are ~2.4–4.6 KB, and
  a certificate chain with ML-DSA can grow by 10+ KB. Check MTUs, header limits (JWTs in
  cookies!), database column sizes and QR codes.

## Phase 4: Migrate key exchange (P0), hybrid first
1. **TLS:** upgrade to OpenSSL 3.5+ / BoringSSL / AWS-LC / Go 1.24+ / rustls and enable
   `X25519MLKEM768`. It's usually the default, so the work is upgrading and removing overrides that
   pin classical curves (the scanner flags these).
2. **SSH:** OpenSSH 9.9+ supports `mlkem768x25519-sha256`, the default from 10.0.
3. **VPN:** IKEv2 with ML-KEM (RFC 9370 multiple key exchanges); WireGuard with a PQ PSK layer
   (e.g. Rosenpass).
4. **Application-level encryption** (envelopes, file encryption, E2E messaging): replace RSA-OAEP
   key wrapping with **ML-KEM-768 + X25519 → HKDF → AES-256-GCM**. See the hybrid in
   `integrations/go/main.go`, or use HPKE with an ML-KEM hybrid KEM where your library supports it.
5. **At-rest data wrapped with RSA:** re-wrap the data keys under ML-KEM or a symmetric KEK. You
   usually don't need to re-encrypt the bulk data (AES-256 is fine).

Keep the classical half for now. Drop to pure ML-KEM only when a regulator requires it or the
hybrid budget hurts.

## Phase 5: Migrate signatures (P1 → P2)
1. **Code, firmware and package signing:** ML-DSA-65, or SLH-DSA for roots that must last
   decades. Dual-sign during transition (classical + PQ) so old verifiers keep working.
2. **PKI:** stand up an ML-DSA root and intermediates in a test hierarchy now. Public WebPKI
   adoption depends on browsers and CA/B Forum rules. Watch for ML-DSA certificates, composite
   certificates, and Merkle Tree Certificates. Private PKI (service mesh, mTLS, IoT) can move
   first.
3. **JWT/JOSE:** internal tokens can switch to HS256 or opaque tokens today. Public-verification
   tokens wait for ML-DSA JOSE algorithms (IETF drafts) in your libraries.
4. **SSH user/host keys:** follow OpenSSH's PQ signature support. Lower priority, because a
   recorded SSH auth can't be "decrypted later".

## Phase 6: Verify and enforce
- **CI gate:** `pqscan.py --fail-on high` on new code (with an allowlist for known, tracked items).
- **Monitoring:** track the share of TLS connections negotiating a PQ group, and alert on
  regressions.
- **Test** for handshake failures from middleboxes that choke on large ClientHellos (more than
  one TCP packet). Most were fixed after Chrome's 2023–24 rollout, but old appliances persist.
- **Re-inventory** quarterly. Retire classical-only paths on a published date.

## Pitfalls
- **Don't roll your own.** Use vetted, constant-time implementations. Side channels are the main
  real-world risk.
- **Don't invent "quantum-safe RSA"** with huge keys. It doesn't work (see `HOW_IT_WORKS.md`).
- **Hybrid KDF must bind the transcript** (ciphertexts and public keys), not just concatenate
  secrets naively.
- **Seed vs expanded keys:** store ML-KEM/ML-DSA private keys as their 32/64-byte seed where
  your library allows (Go does). It's smaller and avoids format mismatches.
- **QKD is not a substitute.** National security agencies (NSA, NCSC, ANSSI, BSI) recommend PQC
  over quantum key distribution for nearly all uses.
