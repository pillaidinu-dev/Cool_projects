# NIST ACVP test vectors for ML-KEM (FIPS 203)

Official known-answer vectors from NIST's Automated Cryptographic Validation Protocol (ACVP)
server repository, `usnistgov/ACVP-Server`, file `internalProjection.json` (vectors with their
expected answers) in:

- `gen-val/json-files/ML-KEM-keyGen-FIPS203/`: 75 key-generation cases (25 per parameter set)
- `gen-val/json-files/ML-KEM-encapDecap-FIPS203/`: 75 encapsulation, 30 decapsulation and
  60 key-check cases

Downloaded 2026-12-07 from the `master` branch and stored gzip-compressed. SHA-256 of the
uncompressed files:

```
1708c2d54d17a53577cd56694c002ef7a6687baaf05d567a077fee770a56d713  ML-KEM-keyGen-FIPS203.json
42d4cf0816c9998fd43259ffd28773944be096a94dff2140346fa3f6de75f055  ML-KEM-encapDecap-FIPS203.json
```

These are works of the US government (NIST) and are not subject to copyright in the US.
They are used by `tests/test_mlkem_acvp.py`.
