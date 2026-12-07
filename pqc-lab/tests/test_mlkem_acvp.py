"""ML-KEM against NIST's official ACVP known-answer vectors (FIPS 203).

Every case in both vector files is checked:
  keyGen          (d, z)        -> exact ek and dk
  encapsulation   (ek, m)       -> exact ciphertext c and shared key k
  decapsulation   (dk, c)       -> exact shared key k (includes rejected, tampered ciphertexts)
  key checks      ek / dk       -> accepted or rejected exactly as NIST expects
"""

import gzip
import json
from pathlib import Path

import pytest

import mlkem

VECTORS = Path(__file__).resolve().parent / "vectors"
PARAMS = {p.name: p for p in mlkem.ALL_PARAMS}


def load(name):
    with gzip.open(VECTORS / f"{name}.json.gz", "rt") as f:
        return json.load(f)


def cases(data, function=None):
    out = []
    for g in data["testGroups"]:
        if function and g.get("function") != function:
            continue
        for t in g["tests"]:
            out.append(pytest.param(PARAMS[g["parameterSet"]], t,
                                    id=f'{g["parameterSet"]}-tc{t["tcId"]}'))
    return out


KEYGEN = load("ML-KEM-keyGen-FIPS203")
ENCDEC = load("ML-KEM-encapDecap-FIPS203")
h = bytes.fromhex


def test_vector_counts():
    # Guard against a silently truncated or swapped vector file.
    assert len(cases(KEYGEN)) == 75
    assert len(cases(ENCDEC, "encapsulation")) == 75
    assert len(cases(ENCDEC, "decapsulation")) == 30
    assert len(cases(ENCDEC, "encapsulationKeyCheck")) + len(cases(ENCDEC, "decapsulationKeyCheck")) == 60


@pytest.mark.parametrize("p,t", cases(KEYGEN))
def test_keygen(p, t):
    ek, dk = mlkem.keygen_internal(p, h(t["d"]), h(t["z"]))
    assert ek.hex().upper() == t["ek"].upper()
    assert dk.hex().upper() == t["dk"].upper()


@pytest.mark.parametrize("p,t", cases(ENCDEC, "encapsulation"))
def test_encapsulation(p, t):
    k, c = mlkem.encaps(p, h(t["ek"]), h(t["m"]))
    assert c.hex().upper() == t["c"].upper()
    assert k.hex().upper() == t["k"].upper()


@pytest.mark.parametrize("p,t", cases(ENCDEC, "decapsulation"))
def test_decapsulation(p, t):
    # Covers valid ciphertexts and modified ones, where the expected k is the
    # implicit-rejection key J(z || c).
    assert mlkem.decaps(p, h(t["dk"]), h(t["c"])).hex().upper() == t["k"].upper()


def _accepted(check, p, key):
    try:
        check(p, key)
        return True
    except ValueError:
        return False


@pytest.mark.parametrize("p,t", cases(ENCDEC, "encapsulationKeyCheck"))
def test_encapsulation_key_check(p, t):
    assert _accepted(mlkem.check_encaps_key, p, h(t["ek"])) == t["testPassed"]


@pytest.mark.parametrize("p,t", cases(ENCDEC, "decapsulationKeyCheck"))
def test_decapsulation_key_check(p, t):
    assert _accepted(mlkem.check_decaps_key, p, h(t["dk"])) == t["testPassed"]
