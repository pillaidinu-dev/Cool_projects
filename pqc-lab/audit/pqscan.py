#!/usr/bin/env python3
# pqscan: ignore-file  (this file is full of the patterns it looks for)
"""
pqscan: find quantum-vulnerable cryptography in a codebase.

Builds a crypto inventory (a lightweight "CBOM") of public-key cryptography
that Shor's algorithm breaks (RSA, ECDSA, ECDH, DH, DSA, Ed25519/X25519),
weak legacy primitives, and any post-quantum crypto already in use. It scans
source in Python, JS/TS, Go, Java/Kotlin, C/C++, Rust, C#, Ruby and PHP, plus
key and certificate files, SSH keys, JWT settings, TLS server configs and
dependency manifests.

    python pqscan.py PATH [--format text|json|md|sarif] [--fail-on high|medium|low]
                          [--exclude GLOB ...] [--out FILE]

Suppress a finding with a `pqscan: ignore` comment on its line, or a whole
file with `pqscan: ignore-file` in its first 5 lines.

It's a heuristic pattern scanner: expect some false positives, and it can't
see crypto hidden behind indirection (for example a key type read from
config). Use it to triage, then confirm by reading the code.

Python 3.9+ and the standard library only. Uses `cryptography`, if installed,
to identify the key types inside certificates.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import sys
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path

SEVERITY_ORDER = {"high": 3, "medium": 2, "low": 1, "info": 0}

SKIP_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "dist", "build", "out", "target",
    "vendor", "__pycache__", ".venv", "venv", "env", ".tox", ".mypy_cache",
    ".pytest_cache", ".next", ".nuxt", "coverage", ".gradle", ".idea",
}
MAX_BYTES = 2_000_000

LANG_EXT = {
    "py": {".py", ".pyi"},
    "js": {".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".vue", ".svelte"},
    "go": {".go"},
    "java": {".java", ".kt", ".kts", ".scala", ".groovy"},
    "c": {".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".hh", ".m", ".mm"},
    "rs": {".rs"},
    "cs": {".cs"},
    "rb": {".rb"},
    "php": {".php"},
    "cfg": {".conf", ".cnf", ".cfg", ".ini", ".yaml", ".yml", ".toml", ".json",
            ".env", ".properties", ".xml", ".tf", ".hcl"},
}
ALL_CODE = set().union(*(v for k, v in LANG_EXT.items() if k != "cfg"))
KEY_EXT = {".pem", ".crt", ".cer", ".key", ".pub", ".csr", ".der", ".p12", ".pfx", ".jks"}


@dataclass
class Rule:
    id: str
    severity: str        # high | medium | low | info
    family: str          # RSA, ECC, DH, ... or PQC
    pattern: re.Pattern
    langs: set           # file extensions this applies to (empty = all text files)
    message: str
    fix: str


@dataclass
class Finding:
    rule: str
    severity: str
    family: str
    file: str
    line: int
    snippet: str
    message: str
    fix: str
    extra: dict = field(default_factory=dict)


def R(id, sev, fam, pat, langs, msg, fix, flags=0):
    exts = set()
    for lang in langs:
        exts |= LANG_EXT[lang]
    return Rule(id, sev, fam, re.compile(pat, flags), exts, msg, fix)


FIX_KEX = "Use hybrid X25519MLKEM768 (TLS) or ML-KEM-768 + X25519 combined via a KDF."
FIX_SIG = "Plan migration to ML-DSA-65 (or SLH-DSA for long-lived roots); consider dual/hybrid signatures in transition."
FIX_ENC = "Replace RSA encryption/key-wrap with ML-KEM-768 (hybrid with X25519) + an AEAD."
FIX_JWT = "Asymmetric JWT algs are quantum-vulnerable. Use HS256 for internal tokens, or track ML-DSA JOSE drafts for public verification."

RULES: list[Rule] = [
    # ---------------- Python ----------------
    R("py-rsa", "high", "RSA", r"\brsa\.generate_private_key\b|\bRSA\.(generate|import_key|importKey)\b|"
      r"\bfrom\s+Crypto(dome)?\.PublicKey\s+import\s+RSA\b|\bimport\s+rsa\b|\brsa\.newkeys\b|"
      r"\bpadding\.(OAEP|PKCS1v15|PSS)\b|\bPKCS1_(OAEP|v1_5)\b|\bparamiko\.RSAKey\b",
      ["py"], "RSA key generation / use", FIX_SIG + " / " + FIX_ENC),
    R("py-ecc", "high", "ECC", r"\bec\.generate_private_key\b|\bec\.(ECDSA|ECDH|SECP\d+[RK]1)\b|"
      r"\bfrom\s+Crypto(dome)?\.PublicKey\s+import\s+ECC\b|\bfrom\s+ecdsa\s+import\b|\bimport\s+ecdsa\b|"
      r"\bSigningKey\.generate\(\s*curve\b|\bcoincurve\b|\bparamiko\.ECDSAKey\b",
      ["py"], "Elliptic-curve signature or key agreement (ECDSA/ECDH)", FIX_SIG + " / " + FIX_KEX),
    R("py-edx", "high", "ECC", r"\b(ed25519|ed448)\.Ed(25519|448)PrivateKey\b|\bx(25519|448)\.X(25519|448)PrivateKey\b|"
      r"\bnacl\.(signing|public)\b|\bparamiko\.Ed25519Key\b",
      ["py"], "Ed25519/X25519 (Curve25519 is broken by Shor too)", FIX_SIG + " / " + FIX_KEX),
    R("py-dh", "high", "DH", r"\bdh\.generate_parameters\b|\bdsa\.generate_private_key\b|\bfrom\s+Crypto(dome)?\.PublicKey\s+import\s+DSA\b",
      ["py"], "Finite-field Diffie-Hellman / DSA", FIX_KEX),

    # ---------------- JavaScript / TypeScript ----------------
    R("js-keypair", "high", "RSA/ECC", r"generateKeyPair(Sync)?\(\s*['\"`](rsa|rsa-pss|ec|ed25519|ed448|x25519|x448|dsa|dh)['\"`]",
      ["js"], "Node crypto generateKeyPair with a quantum-vulnerable algorithm", FIX_SIG + " / " + FIX_KEX),
    R("js-rsa-ops", "high", "RSA", r"\b(publicEncrypt|privateDecrypt|privateEncrypt|publicDecrypt)\s*\(|\bnew\s+NodeRSA\b|"
      r"require\(\s*['\"]node-rsa['\"]\)|from\s+['\"]node-rsa['\"]|createSign\(\s*['\"](RSA-)?SHA\d+",
      ["js"], "RSA encryption/signature via Node crypto or node-rsa", FIX_ENC),
    R("js-ecdh", "high", "DH/ECC", r"\bcreateECDH\s*\(|\bcreateDiffieHellman(Group)?\s*\(|\bgetDiffieHellman\s*\(|"
      r"\bnew\s+(EC|ec)\s*\(\s*['\"](secp256k1|p256|p384|ed25519|curve25519)['\"]|from\s+['\"](elliptic|tweetnacl|@noble/(curves|ed25519|secp256k1))",
      ["js"], "ECDH / DH / elliptic-curve library", FIX_KEX),
    R("js-webcrypto", "high", "RSA/ECC", r"name\s*:\s*['\"](RSA-OAEP|RSA-PSS|RSASSA-PKCS1-v1_5|ECDSA|ECDH|Ed25519|X25519)['\"]",
      ["js"], "WebCrypto quantum-vulnerable algorithm", FIX_SIG + " / " + FIX_KEX),

    R("js-tls-curves", "medium", "ECC", r"""\becdhCurve\s*:\s*['"`](?![^'"`]*MLKEM)[^'"`]+['"`]""",
      ["js"], "Node TLS ecdhCurve pinned to classical curves only (disables the PQ hybrid Node offers by default)",
      "Remove ecdhCurve, or put X25519MLKEM768 first (Node built with OpenSSL 3.5+)."),

    # ---------------- Go ----------------
    R("go-rsa", "high", "RSA", r"\brsa\.(GenerateKey|EncryptOAEP|DecryptOAEP|EncryptPKCS1v15|DecryptPKCS1v15|SignPSS|SignPKCS1v15)\b|\bx509\.ParsePKCS1PrivateKey\b",
      ["go"], "crypto/rsa usage", FIX_SIG + " / " + FIX_ENC),
    R("go-ecc", "high", "ECC", r"\becdsa\.(GenerateKey|Sign|SignASN1)\b|\bed25519\.(GenerateKey|Sign|NewKeyFromSeed)\b|"
      r"\becdh\.(P256|P384|P521|X25519)\(\)|\belliptic\.P(224|256|384|521)\(\)|\bsecp256k1\b",
      ["go"], "crypto/ecdsa, ed25519 or ecdh usage", FIX_SIG + " / " + FIX_KEX),
    R("go-tls-curves", "medium", "ECC", r"CurvePreferences\s*:\s*\[\]tls\.CurveID\{(?![^}]*MLKEM)[^}]*\}",
      ["go"], "TLS CurvePreferences pinned to classical curves only (disables Go's default PQ hybrid)",
      "Add tls.X25519MLKEM768 first, or remove CurvePreferences to use Go 1.24+ defaults."),

    # ---------------- Java / Kotlin ----------------
    R("java-kpg", "high", "RSA/ECC", r"(KeyPairGenerator|KeyFactory|KeyAgreement)\.getInstance\(\s*\"(RSA|RSASSA-PSS|EC|ECDSA|ECDH|DH|DiffieHellman|DSA|Ed25519|Ed448|EdDSA|X25519|X448|XDH)\"",
      ["java"], "JCA key generation / agreement with a quantum-vulnerable algorithm", FIX_SIG + " / " + FIX_KEX),
    R("java-cipher-sig", "high", "RSA/ECC", r"(Cipher|Signature)\.getInstance\(\s*\"(RSA[/\"]|\w*with(RSA|ECDSA|DSA)|Ed25519|EdDSA|RSASSA-PSS)",
      ["java"], "JCA RSA cipher or RSA/ECDSA signature", FIX_SIG + " / " + FIX_ENC),

    # ---------------- C / C++ (OpenSSL, mbedTLS, libsodium) ----------------
    R("c-openssl", "high", "RSA/ECC", r"\b(RSA_generate_key(_ex)?|RSA_public_encrypt|RSA_private_decrypt|RSA_sign|EC_KEY_new_by_curve_name|"
      r"ECDSA_do_sign|ECDSA_sign|ECDH_compute_key|DH_generate_key|DSA_generate_key|EVP_PKEY_(RSA|EC|DH|DSA|ED25519|X25519)\b|"
      r"EVP_PKEY_CTX_new_id\(\s*EVP_PKEY_(RSA|EC|ED25519|X25519))",
      ["c"], "OpenSSL classical public-key API", "OpenSSL 3.5+: use EVP_PKEY 'ML-KEM-768' / 'ML-DSA-65' by name. " + FIX_KEX),
    R("c-other", "high", "RSA/ECC", r"\bmbedtls_(rsa|ecdsa|ecdh|ecp|dhm)_\w+|\bcrypto_(sign|box|kx|scalarmult)(_\w+)?\s*\(|\bwc_(Make)?Rsa\w*|\bwc_ecc_\w+",
      ["c"], "mbedTLS / libsodium / wolfSSL classical public-key API", FIX_SIG + " / " + FIX_KEX),

    # ---------------- Rust ----------------
    R("rs-crates", "high", "RSA/ECC", r"\b(rsa::(RsaPrivateKey|RsaPublicKey|Oaep|Pkcs1v15\w*)|p256::|p384::|k256::|ed25519_dalek|x25519_dalek|"
      r"ring::(signature::(RSA_\w+|ECDSA_\w+|ED25519)|agreement::(X25519|ECDH_\w+)))",
      ["rs"], "Rust classical public-key crate", FIX_SIG + " / " + FIX_KEX),

    # ---------------- C# / Ruby / PHP ----------------
    R("cs-rsa-ecc", "high", "RSA/ECC", r"\b(RSA|ECDsa|ECDiffieHellman|DSA)(CryptoServiceProvider|Cng|OpenSsl)?\.Create\s*\(|\bnew\s+RSACryptoServiceProvider\b",
      ["cs"], ".NET classical public-key API", FIX_SIG + " / " + FIX_KEX),
    R("rb-php", "high", "RSA/ECC", r"OpenSSL::PKey::(RSA|EC|DH|DSA)|\bopenssl_pkey_new\b|\bopenssl_(public|private)_(encrypt|decrypt)\b|OPENSSL_KEYTYPE_(RSA|EC|DH|DSA)|phpseclib\\\\?Crypt\\\\?RSA",
      ["rb", "php"], "Ruby/PHP OpenSSL classical public-key API", FIX_SIG + " / " + FIX_KEX),

    # ---------------- JWT / JOSE (any language or config) ----------------
    R("jwt-asym", "medium", "RSA/ECC", r"""(?i)\b(alg(orithms?)?|signing_?alg\w*)\b["']?\s*[:=]\s*\[?\s*["'](RS|PS|ES)(256|384|512)K?["']|['"]EdDSA['"]""",
      ["py", "js", "go", "java", "cs", "rb", "php", "cfg", "rs"],
      "JWT/JOSE asymmetric signature algorithm (RS*/PS*/ES*/EdDSA)", FIX_JWT),

    # ---------------- TLS / SSH server config ----------------
    R("cfg-tls-groups", "medium", "ECC", r"(?i)^\s*(ssl_ecdh_curve|ssl_conf_command\s+Groups|SSLOpenSSLConfCmd\s+(Curves|Groups)|Groups\s*=|ecdh-curve|ecdhCurve)\b(?!.*MLKEM)",
      ["cfg"] , "TLS key-exchange groups set without a post-quantum hybrid",
      "Put X25519MLKEM768 first (OpenSSL 3.5+, BoringSSL, Go 1.24+, nginx with OpenSSL 3.5)."),
    R("cfg-ssh-kex", "medium", "ECC", r"(?i)^\s*KexAlgorithms\b(?!.*(mlkem768x25519|sntrup761x25519))",
      ["cfg"], "SSH KexAlgorithms without a post-quantum hybrid",
      "OpenSSH 9.9+: prefer mlkem768x25519-sha256 (or sntrup761x25519-sha512)."),

    # ---------------- Dependency manifests ----------------
    R("dep-classical", "low", "RSA/ECC", r"""(?im)^\s*["']?(node-rsa|jsencrypt|elliptic|tweetnacl|eccrypto|secp256k1|ecdsa|rsa|pycryptodome|pycryptodomex|pycrypto|paramiko|python-jose|jwcrypto)["']?\s*[:=<>~!\s]""",
      ["cfg"], "Dependency that provides classical public-key crypto (check how it's used)",
      "Inventory its use; plan a PQ-capable replacement."),

    # ---------------- Legacy primitives (classically weak too) ----------------
    R("weak-hash", "low", "HASH", r"""(?i)\b(md5|sha1)\b\s*\(|createHash\(\s*['"](md5|sha1)['"]|hashlib\.(md5|sha1)\b|MessageDigest\.getInstance\("(MD5|SHA-?1)"\)|\bcrypto/(md5|sha1)\b""",
      ["py", "js", "go", "java", "c", "rs", "cs", "rb", "php"],
      "MD5/SHA-1 (already broken classically; fine only for non-security checksums)",
      "Use SHA-256/SHA-3 (or BLAKE2/3) for anything security-relevant."),
    R("weak-sym", "info", "SYM", r"(?i)\b(aes[-_]?128|AES_128|aes128)\b",
      ["py", "js", "go", "java", "c", "rs", "cs", "rb", "php", "cfg"],
      "AES-128: Grover's algorithm halves its effective strength in theory (NIST still considers it acceptable)",
      "Prefer AES-256 for data that must stay secret for decades."),

    # ---------------- Post-quantum already present (good) ----------------
    R("pqc-present", "info", "PQC", r"(?i)\b(ml[-_]?kem(\d+)?|mlkem\d*|kyber\d*|ml[-_]?dsa(\d+)?|dilithium\d*|slh[-_]?dsa|sphincs|falcon[-_]?\d+|fn[-_]?dsa|"
      r"x25519mlkem768|mlkem768x25519|sntrup761|liboqs|oqs[-_]provider|hqc[-_]?\d+|mceliece)\b",
      [], "Post-quantum algorithm or library in use", "Good: verify it's used in hybrid mode where appropriate."),
]

PEM_RE = re.compile(r"-----BEGIN ([A-Z0-9 ]+)-----")
SSH_PUB_RE = re.compile(r"\b(ssh-rsa|ssh-dss|ecdsa-sha2-nistp\d+|ssh-ed25519|sk-ssh-ed25519@openssh\.com|sk-ecdsa-sha2-nistp256@openssh\.com) AAAA")


def is_suppressed(line: str) -> bool:
    return "pqscan: ignore" in line


def classify_pem(label: str, block: str) -> tuple[str, str, str]:
    """Returns (severity, family, description) for a PEM block."""
    label = label.strip()
    if "RSA" in label:
        return "high", "RSA", f"RSA key material ({label})"
    if "EC " in label or label.startswith("EC"):
        return "high", "ECC", f"Elliptic-curve key material ({label})"
    if "DSA" in label or "DH PARAMETERS" in label:
        return "high", "DH", f"DSA/DH material ({label})"
    if label in ("CERTIFICATE", "CERTIFICATE REQUEST", "PUBLIC KEY", "PRIVATE KEY", "TRUSTED CERTIFICATE"):
        kind = _key_type_from_pem(block)
        if kind:
            fam = "PQC" if kind.startswith(("ML-", "SLH-")) else ("RSA" if kind.startswith("RSA") else "ECC")
            sev = "info" if fam == "PQC" else "high"
            return sev, fam, f"{label.title()} with {kind} key"
        return "medium", "?", f"{label.title()} (install 'cryptography' to identify the key type)"
    if "OPENSSH PRIVATE KEY" in label:
        return "high", "RSA/ECC", "OpenSSH private key (RSA/ECDSA/Ed25519, all quantum-vulnerable)"
    return "low", "?", f"PEM block {label}"


def _key_type_from_pem(block: str) -> str | None:
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import dsa, ec, ed448, ed25519, rsa, x448, x25519
    except ImportError:
        return None
    data = block.encode()
    key = None
    for loader in (lambda d: x509.load_pem_x509_certificate(d).public_key(),
                   lambda d: x509.load_pem_x509_csr(d).public_key(),
                   lambda d: serialization.load_pem_public_key(d),
                   lambda d: serialization.load_pem_private_key(d, password=None)):
        try:
            key = loader(data)
            break
        except Exception:
            continue
    if key is None:
        # Unparseable by this cryptography version: may be a PQ key (OIDs 2.16.840.1.101.3.4.4.x / .3.17-31)
        return None
    if isinstance(key, (rsa.RSAPublicKey, rsa.RSAPrivateKey)):
        return f"RSA-{key.key_size}"
    if isinstance(key, (ec.EllipticCurvePublicKey, ec.EllipticCurvePrivateKey)):
        return f"EC {key.curve.name}"
    if isinstance(key, (ed25519.Ed25519PublicKey, ed25519.Ed25519PrivateKey)):
        return "Ed25519"
    if isinstance(key, (ed448.Ed448PublicKey, ed448.Ed448PrivateKey)):
        return "Ed448"
    if isinstance(key, (x25519.X25519PublicKey, x25519.X25519PrivateKey, x448.X448PublicKey, x448.X448PrivateKey)):
        return "X25519/X448"
    if isinstance(key, (dsa.DSAPublicKey, dsa.DSAPrivateKey)):
        return "DSA"
    return type(key).__name__


def iter_files(root: Path, excludes: list[str]):
    if root.is_file():
        yield root
        return
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = os.path.relpath(dirpath, root)
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS
                       and not any(fnmatch.fnmatch(os.path.normpath(os.path.join(rel_dir, d)), ex) for ex in excludes)]
        for name in filenames:
            rel = os.path.normpath(os.path.join(rel_dir, name))
            if any(fnmatch.fnmatch(rel, ex) or fnmatch.fnmatch(name, ex) for ex in excludes):
                continue
            yield Path(dirpath) / name


def scan_file(path: Path, root: Path) -> list[Finding]:
    try:
        if path.stat().st_size > MAX_BYTES:
            return []
        raw = path.read_bytes()
    except OSError:
        return []
    if b"\0" in raw[:4096]:
        return []  # binary
    text = raw.decode("utf-8", errors="replace")
    head = "\n".join(text.splitlines()[:5])
    if "pqscan: ignore-file" in head:
        return []
    rel = str(path.relative_to(root)) if path != root else path.name
    ext = path.suffix.lower()
    name = path.name.lower()
    if name.startswith(".env") or name in ("dockerfile", "sshd_config", "ssh_config", "nginx.conf", "httpd.conf"):
        ext = ".conf"
    if name in ("requirements.txt", "pipfile", "gemfile", "go.mod", "cargo.toml", "pyproject.toml",
                "package.json", "composer.json", "pom.xml", "build.gradle") or (name.startswith("requirements") and ext == ".txt"):
        ext = ".toml" if ext not in LANG_EXT["cfg"] else ext
    lines = text.splitlines()
    findings: list[Finding] = []
    pqc_lines: list[int] = []

    # 1. Key / certificate material (any text file, since keys get pasted everywhere)
    for m in PEM_RE.finditer(text):
        label = m.group(1)
        end = text.find(f"-----END {label}-----", m.end())
        block = text[m.start(): end + len(label) + 14] if end != -1 else ""
        line_no = text.count("\n", 0, m.start()) + 1
        if is_suppressed(lines[line_no - 1]):
            continue
        sev, fam, desc = classify_pem(label, block)
        private = "PRIVATE KEY" in label
        if private:
            desc += ". PRIVATE KEY COMMITTED TO THE REPO: rotate it and move it to a secret store"
        findings.append(Finding("key-material", sev, fam, rel, line_no, m.group(0), desc,
                                "Re-issue with a PQ or hybrid algorithm when your PKI supports it (ML-DSA certificates are emerging)."
                                if not private else "Remove from VCS history, rotate, then use a secret manager.",
                                {"private": private}))
    for i, line in enumerate(lines, 1):
        mm = SSH_PUB_RE.search(line)
        if mm and not is_suppressed(line):
            findings.append(Finding("ssh-key", "medium", "RSA/ECC", rel, i, mm.group(1),
                                    f"SSH public key ({mm.group(1)}): authentication would be forgeable by a quantum attacker",
                                    "Low urgency: auth isn't harvestable, but track OpenSSH PQ signature support."))

    # 2. Pattern rules
    file_has_pqc = bool(PQC_RE.search(text))
    if ext not in ALL_CODE and ext not in LANG_EXT["cfg"] and ext not in KEY_EXT and ext not in {".md", ".txt", ".sh"}:
        return findings
    for rule in RULES:
        if rule.langs and ext not in rule.langs:
            continue
        if not rule.langs and ext in {".md", ".txt"}:
            continue  # don't count docs that merely mention PQC
        for i, line in enumerate(lines, 1):
            if len(line) > 2000 or is_suppressed(line):
                continue
            mm = rule.pattern.search(line)
            if not mm:
                continue
            sev, msg, fix = rule.severity, rule.message, pick_fix(rule, line)
            if rule.id == "pqc-present":
                pqc_lines.append(i)
                continue
            if file_has_pqc and sev == "high" and KEX_RE.search(line):
                # Classical key agreement in a file that also uses a PQ KEM is
                # almost always the classical half of a hybrid: correct usage.
                sev = "info"
                msg = "Classical key exchange next to post-quantum KEM (likely the classical half of a hybrid: OK)"
                fix = "Confirm both shared secrets feed the KDF."
            findings.append(Finding(rule.id, sev, rule.family, rel, i, line.strip()[:160], msg, fix))
    if pqc_lines:
        findings.append(Finding("pqc-present", "info", "PQC", rel, pqc_lines[0], lines[pqc_lines[0] - 1].strip()[:160],
                                f"Post-quantum algorithm or library referenced ({len(pqc_lines)} line(s))",
                                "Good: confirm it's used in hybrid mode where appropriate."))
    return findings


KEX_RE = re.compile(r"(?i)ecdh|x25519|x448|diffie|\bdh\.|keyagreement|agreement::|crypto_(kx|box|scalarmult)")
ENC_RE = re.compile(r"(?i)encrypt|decrypt|oaep|cipher\.getinstance|wrap")
SIG_RE = re.compile(r"(?i)sign|ecdsa|ed25519|ed448|pss|pkcs1v15|dsa|eddsa")
PQC_RE = re.compile(r"(?i)\b(ml[-_]?kem\d*|mlkem\d*|kyber\d*|ml[-_]?dsa\d*|slh[-_]?dsa|x25519mlkem768|liboqs)\b")


def pick_fix(rule: Rule, line: str) -> str:
    """Rules that cover several uses get a fix specific to the matched line."""
    if " / " not in rule.fix:
        return rule.fix
    if KEX_RE.search(line):
        return FIX_KEX
    if ENC_RE.search(line):
        return FIX_ENC
    if SIG_RE.search(line):
        return FIX_SIG
    return rule.fix


def scan(root: Path, excludes: list[str]) -> list[Finding]:
    out: list[Finding] = []
    for f in iter_files(root, excludes):
        out.extend(scan_file(f, root if root.is_dir() else root.parent))
    out.sort(key=lambda f: (-SEVERITY_ORDER[f.severity], f.file, f.line))
    return out


# ---------------------------------------------------------------- reporting
def summary(findings: list[Finding]) -> dict:
    sev = Counter(f.severity for f in findings)
    fam = Counter(f.family for f in findings if f.family != "PQC")
    files = len({f.file for f in findings if f.severity in ("high", "medium")})
    return {"by_severity": dict(sev), "by_family": dict(fam),
            "files_with_vulnerable_crypto": files,
            "pqc_detected": any(f.family == "PQC" for f in findings)}


def readiness(findings: list[Finding]) -> str:
    s = summary(findings)
    hi, pq = s["by_severity"].get("high", 0), s["pqc_detected"]
    if hi == 0 and s["by_severity"].get("medium", 0) == 0:
        return "No quantum-vulnerable public-key crypto found in source."
    if pq:
        return "Partially migrated: post-quantum crypto is present, but classical public-key usage remains."
    return "Not started: quantum-vulnerable public-key crypto found and no post-quantum crypto detected."


def render_text(findings: list[Finding], root: str, status: str) -> str:
    out = [f"pqscan report for {root}", status, ""]
    s = summary(findings)
    out.append("Severity: " + ", ".join(f"{k}={s['by_severity'].get(k, 0)}" for k in ("high", "medium", "low", "info")))
    if s["by_family"]:
        out.append("Families: " + ", ".join(f"{k}={v}" for k, v in sorted(s["by_family"].items())))
    out.append("")
    for f in findings:
        out.append(f"[{f.severity.upper():6}] {f.file}:{f.line}  {f.message}")
        out.append(f"          {f.snippet}")
        out.append(f"          -> {f.fix}")
    if not findings:
        out.append("No findings.")
    return "\n".join(out)


def render_md(findings: list[Finding], root: str, status: str) -> str:
    s = summary(findings)
    out = [f"# Quantum-readiness audit: `{root}`", "", f"**Status:** {status}", "",
           "| Severity | Count |", "|---|---|"]
    for k in ("high", "medium", "low", "info"):
        out.append(f"| {k} | {s['by_severity'].get(k, 0)} |")
    out += ["", "## Findings", "", "| Severity | Location | What | Fix |", "|---|---|---|---|"]
    for f in findings:
        esc = lambda t: t.replace("|", "\\|")
        out.append(f"| {f.severity} | `{f.file}:{f.line}` | {esc(f.message)}<br>`{esc(f.snippet[:90])}` | {esc(f.fix)} |")
    return "\n".join(out) + "\n"


def render_sarif(findings: list[Finding]) -> str:
    level = {"high": "error", "medium": "warning", "low": "note", "info": "note"}
    rules = {f.rule: {"id": f.rule, "shortDescription": {"text": f.message[:120]},
                      "help": {"text": f.fix}} for f in findings}
    return json.dumps({
        "version": "2.1.0",
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "runs": [{
            "tool": {"driver": {"name": "pqscan", "rules": list(rules.values())}},
            "results": [{
                "ruleId": f.rule, "level": level[f.severity],
                "message": {"text": f"{f.message}. Fix: {f.fix}"},
                "locations": [{"physicalLocation": {"artifactLocation": {"uri": f.file},
                                                    "region": {"startLine": f.line}}}],
            } for f in findings],
        }],
    }, indent=2)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Find quantum-vulnerable cryptography.")
    ap.add_argument("path", nargs="?", default=".")
    ap.add_argument("--format", choices=["text", "json", "md", "sarif"], default="text")
    ap.add_argument("--fail-on", choices=["high", "medium", "low", "never"], default="never",
                    help="exit 1 if any finding is at or above this severity (for CI)")
    ap.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                    help="path glob to skip, relative to PATH (repeatable)")
    ap.add_argument("--min-severity", choices=["high", "medium", "low", "info"], default="info")
    ap.add_argument("--out", help="write report to this file instead of stdout")
    args = ap.parse_args(argv)

    root = Path(args.path).resolve()
    if not root.exists():
        ap.error(f"{root} does not exist")
    all_findings = scan(root, args.exclude)
    status = readiness(all_findings)  # judged on everything, before display filtering
    findings = [f for f in all_findings
                if SEVERITY_ORDER[f.severity] >= SEVERITY_ORDER[args.min_severity]]
    if args.format == "json":
        report = json.dumps({"root": str(args.path), "status": status,
                             "summary": summary(findings), "findings": [asdict(f) for f in findings]}, indent=2)
    elif args.format == "md":
        report = render_md(findings, args.path, status)
    elif args.format == "sarif":
        report = render_sarif(findings)
    else:
        report = render_text(findings, args.path, status)
    if args.out:
        Path(args.out).write_text(report)
    else:
        print(report)
    if args.fail_on != "never" and any(SEVERITY_ORDER[f.severity] >= SEVERITY_ORDER[args.fail_on] for f in findings):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
