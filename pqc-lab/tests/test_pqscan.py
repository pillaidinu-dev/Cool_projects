"""Detection and false-positive tests for the quantum-vulnerability scanner."""

import json
import textwrap

import pytest

import pqscan

SAMPLES = {
    "app/keys.py": """
        from cryptography.hazmat.primitives.asymmetric import rsa, ec
        k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        e = ec.generate_private_key(ec.SECP256R1())
    """,
    "web/sign.js": """
        const { generateKeyPairSync, publicEncrypt } = require('crypto');
        const kp = generateKeyPairSync('rsa', { modulusLength: 2048 });
        const ct = publicEncrypt(kp.publicKey, buf);
        const agent = new https.Agent({ ecdhCurve: 'X25519:P-256' });
        const k = await crypto.subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, true, ["sign"]);
    """,
    "svc/main.go": """
        priv, _ := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
        cfg := &tls.Config{CurvePreferences: []tls.CurveID{tls.X25519, tls.CurveP256}}
    """,
    "svc/Crypto.java": """
        KeyPairGenerator g = KeyPairGenerator.getInstance("RSA");
        Signature s = Signature.getInstance("SHA256withECDSA");
    """,
    "native/k.c": "EVP_PKEY_CTX *c = EVP_PKEY_CTX_new_id(EVP_PKEY_RSA, NULL);",
    "rs/src/lib.rs": "use ed25519_dalek::SigningKey;",
    "auth/jwt.py": 'token = jwt.encode(claims, key, algorithm="RS256")',
    "deploy/nginx.conf": "ssl_ecdh_curve X25519:prime256v1;",
    "deploy/sshd_config": "KexAlgorithms curve25519-sha256",
    "requirements.txt": "paramiko==3.4\nrequests==2.32\n",
}

SAFE = {
    "ok/jwt_hmac.js": "jwt.sign(payload, secret, { algorithm: 'HS256' });",
    "ok/passwords.js": "const h = bcrypt.hashSync(pw, 10);",
    "ok/aes.py": "AESGCM(os.urandom(32)).encrypt(nonce, data, None)",
    "ok/nginx.conf": "ssl_ecdh_curve X25519MLKEM768:X25519;",
    "ok/sshd_config": "KexAlgorithms mlkem768x25519-sha256,curve25519-sha256",
    "ok/go_tls.go": "cfg := &tls.Config{CurvePreferences: []tls.CurveID{tls.X25519MLKEM768, tls.X25519}}",
    "ok/node_tls.js": "tls.connect({ port, ecdhCurve: 'X25519MLKEM768:X25519' });",
    "ok/readme.md": "We used to use rsa.generate_private_key, now ML-KEM.",
    "ok/suppressed.py": "k = rsa.generate_private_key(65537, 2048)  # pqscan: ignore",
}


def write(root, files):
    for rel, body in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(textwrap.dedent(body))


@pytest.fixture
def repo(tmp_path):
    write(tmp_path, SAMPLES)
    write(tmp_path, SAFE)
    return tmp_path


def by_file(findings):
    out = {}
    for f in findings:
        out.setdefault(f.file, set()).add(f.rule)
    return out


def test_detects_across_languages(repo):
    got = by_file(pqscan.scan(repo, []))
    expect = {
        "app/keys.py": {"py-rsa", "py-ecc"},
        "web/sign.js": {"js-keypair", "js-rsa-ops", "js-webcrypto", "js-tls-curves"},
        "svc/main.go": {"go-ecc", "go-tls-curves"},
        "svc/Crypto.java": {"java-kpg", "java-cipher-sig"},
        "native/k.c": {"c-openssl"},
        "rs/src/lib.rs": {"rs-crates"},
        "auth/jwt.py": {"jwt-asym"},
        "deploy/nginx.conf": {"cfg-tls-groups"},
        "deploy/sshd_config": {"cfg-ssh-kex"},
        "requirements.txt": {"dep-classical"},
    }
    for path, rules in expect.items():
        assert rules <= got.get(path, set()), f"{path}: expected {rules}, got {got.get(path)}"


def test_no_false_positives_on_safe_code(repo):
    got = by_file(pqscan.scan(repo, []))
    for path in SAFE:
        non_pqc = {r for r in got.get(path, set()) if r != "pqc-present"}
        assert not non_pqc, f"{path} wrongly flagged: {non_pqc}"


def test_hybrid_key_exchange_is_downgraded(tmp_path):
    write(tmp_path, {"h.py": """
        a = x25519.X25519PrivateKey.generate()
        kem = oqs.KeyEncapsulation("ML-KEM-768")
    """})
    fs = pqscan.scan(tmp_path, [])
    x = [f for f in fs if f.rule == "py-edx"]
    assert x and all(f.severity == "info" for f in x)
    assert any(f.rule == "pqc-present" for f in fs)


def test_exclude_and_ignore_file(repo):
    (repo / "gen.py").write_text("# pqscan: ignore-file\nrsa.generate_private_key(1, 2)\n")
    files = {f.file for f in pqscan.scan(repo, ["svc/*", "deploy"])}
    assert "gen.py" not in files
    assert not any(f.startswith(("svc/", "deploy/")) for f in files)


def test_certificate_key_types(tmp_path):
    crypto = pytest.importorskip("cryptography")  # noqa: F841
    import datetime

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec, rsa
    from cryptography.x509.oid import NameOID

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "t")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(1)
            .not_valid_before(now).not_valid_after(now + datetime.timedelta(days=1))
            .sign(key, hashes.SHA256()))
    (tmp_path / "server.crt").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    ec_key = ec.generate_private_key(ec.SECP384R1())
    (tmp_path / "id.key").write_bytes(ec_key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))

    fs = {f.file: f for f in pqscan.scan(tmp_path, []) if f.rule == "key-material"}
    assert "RSA-2048" in fs["server.crt"].message and fs["server.crt"].severity == "high"
    assert "secp384r1" in fs["id.key"].message and fs["id.key"].extra["private"]


def test_cli_formats_and_exit_code(repo, capsys):
    assert pqscan.main([str(repo), "--format", "json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["summary"]["by_severity"]["high"] > 0
    assert pqscan.main([str(repo), "--fail-on", "high", "--format", "sarif"]) == 1
    sarif = json.loads(capsys.readouterr().out)
    assert sarif["runs"][0]["results"]
    assert pqscan.main([str(repo / "ok"), "--fail-on", "high"]) == 0
