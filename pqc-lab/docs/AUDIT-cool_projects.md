# Quantum-readiness audit: `Cool_projects`

**Date:** 2026-12-07 · **Method:** `pqscan.py . --exclude pqc-lab` plus a manual review of
auth, deployment and outbound connections.

## Verdict: no quantum-vulnerable cryptography in the code you own

The scanner found **0** findings at every severity. A manual review agrees:

| Where | Crypto | Quantum status |
|---|---|---|
| `server/src/auth.js` (PlanSync) | JWT, `jsonwebtoken` default **HS256** (HMAC-SHA256 with a shared secret) | ✅ Safe. Symmetric: Grover's algorithm leaves ~128-bit security with a strong secret |
| `server/src/db.js` | **bcrypt** password hashing | ✅ Safe. Hashing isn't affected by Shor's algorithm |
| Dashboards (`nfl-`, `nba-`, `momentum-`) | Outbound HTTPS (e.g. ESPN's API) with Node's default TLS settings | ✅ Likely already PQ-hybrid (see below) |
| `render.yaml` deployment | TLS terminated by Render's edge | ⚠️ Outside your code: depends on Render |

No private keys, certificates, SSH keys or asymmetric JWT algorithms are committed.

## Where quantum risk actually sits (outside your code)

1. **Inbound TLS (browser → Render).** Render terminates HTTPS. Whether that handshake uses
   `X25519MLKEM768` depends on Render's edge. Modern browsers offer it. Check with:
   ```bash
   openssl s_client -connect <your-app>.onrender.com:443 -groups X25519MLKEM768 -brief </dev/null
   ```
   (needs an OpenSSL 3.5+ client). If it negotiates only X25519, the risk is "harvest now,
   decrypt later" of session traffic. For a dating-app prototype and sports dashboards that's
   low-impact, but it's worth knowing.
2. **Outbound HTTPS from your servers: already in good shape.** Your Dockerfiles use
   `node:22-slim`. Current Node 22 releases bundle **OpenSSL 3.5**. I tested Node 22.23.5
   (OpenSSL 3.5.9) against a local server that accepts *only* `X25519MLKEM768`: Node's default
   client connected, and a client pinned to classical `X25519` was rejected. So outbound calls to
   servers that support the hybrid (Cloudflare, Google and many others) are protected against
   harvest-now-decrypt-later with no code changes. Keep it that way:
   - don't set `ecdhCurve` in Node TLS/HTTPS options (the scanner flags it if you do);
   - rebuild images regularly so the floating `node:22-slim` tag keeps picking up OpenSSL fixes.
   Whether a given *remote* API negotiates the hybrid depends on that server.

## Not quantum-related, noticed in passing

- `server/src/auth.js:3` falls back to the hardcoded secret `'dev-secret-change-me'` if
  `JWT_SECRET` is unset. `render.yaml` generates one, so Render deploys are fine. Any other
  deployment that forgets the variable would accept forged tokens. Consider failing at startup
  when `NODE_ENV=production` and `JWT_SECRET` is missing.

## Recommendation

Nothing to migrate in code. Keep it that way: the `pqc-lab` CI job runs the scanner on every PR,
so new RSA/ECDSA usage gets noticed.
