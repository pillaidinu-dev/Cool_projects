"""Correctness tests for the educational ML-KEM, including byte-for-byte
interoperability with two independent production implementations."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

import mlkem

GO_DIR = Path(__file__).resolve().parent.parent / "integrations" / "go"


@pytest.mark.parametrize("p", mlkem.ALL_PARAMS, ids=lambda p: p.name)
def test_roundtrip_and_sizes(p):
    ek, dk = mlkem.keygen(p)
    assert (len(ek), len(dk)) == (p.ek_len, p.dk_len)
    key_b, ct = mlkem.encaps(p, ek)
    assert len(ct) == p.ct_len and len(key_b) == 32
    assert mlkem.decaps(p, dk, ct) == key_b


@pytest.mark.parametrize("p", mlkem.ALL_PARAMS, ids=lambda p: p.name)
def test_tampered_ciphertext_implicit_rejection(p):
    ek, dk = mlkem.keygen(p)
    key, ct = mlkem.encaps(p, ek)
    bad = bytes([ct[0] ^ 1]) + ct[1:]
    rejected = mlkem.decaps(p, dk, bad)
    assert rejected != key
    # implicit rejection key is deterministic: J(z || c)
    assert rejected == mlkem.J(dk[-32:] + bad)


def test_deterministic_keygen_and_encaps():
    seed = bytes(range(64))
    assert mlkem.keygen(mlkem.ML_KEM_768, seed) == mlkem.keygen(mlkem.ML_KEM_768, seed)
    ek, _ = mlkem.keygen(mlkem.ML_KEM_768, seed)
    m = b"\x42" * 32
    assert mlkem.encaps(mlkem.ML_KEM_768, ek, m) == mlkem.encaps(mlkem.ML_KEM_768, ek, m)


def test_input_validation():
    p = mlkem.ML_KEM_768
    ek, dk = mlkem.keygen(p)
    # coefficient 0xFFF >= q must fail the modulus check
    bad_ek = b"\xff\xff\xff" + ek[3:]
    with pytest.raises(ValueError, match="modulus"):
        mlkem.encaps(p, bad_ek)
    with pytest.raises(ValueError):
        mlkem.encaps(p, ek[:-1])
    _, ct = mlkem.encaps(p, ek)
    i = 384 * p.k + 50  # a byte inside the embedded copy of ek
    corrupted_dk = dk[:i] + bytes([dk[i] ^ 1]) + dk[i + 1:]
    with pytest.raises(ValueError, match="hash"):
        mlkem.decaps(p, corrupted_dk, ct)


def test_ntt_inverse_and_multiplication():
    import random
    rng = random.Random(1)
    f = [rng.randrange(mlkem.Q) for _ in range(256)]
    g = [rng.randrange(mlkem.Q) for _ in range(256)]
    assert mlkem.ntt_inv(mlkem.ntt(f)) == f
    # schoolbook multiplication in Z_q[X]/(X^256 + 1)
    h = [0] * 256
    for i in range(256):
        for j in range(256):
            k = i + j
            if k < 256:
                h[k] += f[i] * g[j]
            else:
                h[k - 256] -= f[i] * g[j]
    h = [x % mlkem.Q for x in h]
    assert mlkem.ntt_inv(mlkem.multiply_ntts(mlkem.ntt(f), mlkem.ntt(g))) == h


# ---------------------------------------------------------- liboqs interop
@pytest.mark.parametrize("p", mlkem.ALL_PARAMS, ids=lambda p: p.name)
def test_interop_liboqs(p):
    oqs = pytest.importorskip("oqs")
    for _ in range(3):
        # liboqs deterministic keygen from the same 64-byte seed (d || z) gives identical keys
        seed = os.urandom(64)
        with oqs.KeyEncapsulation(p.name) as kem:
            pk = kem.generate_keypair_seed(seed)
            sk = kem.export_secret_key()
        assert (pk, sk) == mlkem.keygen(p, seed)
        # liboqs encapsulates -> we decapsulate
        with oqs.KeyEncapsulation(p.name) as kem:
            ct, ss = kem.encap_secret(pk)
        assert mlkem.decaps(p, sk, ct) == ss
        # we encapsulate -> liboqs decapsulates
        key, ct = mlkem.encaps(p, pk)
        with oqs.KeyEncapsulation(p.name, secret_key=sk) as kem:
            assert kem.decap_secret(ct) == key
            bad = ct[:-1] + bytes([ct[-1] ^ 0x80])
            assert kem.decap_secret(bad) == mlkem.decaps(p, sk, bad)


# ---------------------------------------------------------- Go crypto/mlkem interop
@pytest.fixture(scope="module")
def go_bin(tmp_path_factory):
    if shutil.which("go") is None:
        pytest.skip("go not installed")
    out = tmp_path_factory.mktemp("go") / "pqclab"
    try:
        subprocess.run(["go", "build", "-o", str(out), "."], cwd=GO_DIR, check=True,
                       capture_output=True, timeout=300)
    except subprocess.CalledProcessError as e:
        pytest.skip(f"go build failed (needs Go 1.24+): {e.stderr.decode()[:200]}")
    return str(out)


def _go(go_bin, *args):
    return subprocess.run([go_bin, "interop", *args], check=True, capture_output=True,
                          text=True).stdout.split()


def test_interop_go_stdlib(go_bin):
    p = mlkem.ML_KEM_768
    for _ in range(3):
        seed = os.urandom(64)
        ek, dk = mlkem.keygen(p, seed)
        assert bytes.fromhex(_go(go_bin, "keygen", seed.hex())[0]) == ek
        ct_hex, key_hex = _go(go_bin, "encaps", ek.hex())
        assert mlkem.decaps(p, dk, bytes.fromhex(ct_hex)).hex() == key_hex
        key, ct = mlkem.encaps(p, ek)
        assert _go(go_bin, "decaps", seed.hex(), ct.hex())[0] == key.hex()
