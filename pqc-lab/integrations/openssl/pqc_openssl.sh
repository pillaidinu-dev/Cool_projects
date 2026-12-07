#!/usr/bin/env bash
# Post-quantum crypto with the OpenSSL 3.5+ command line (ML-KEM, ML-DSA and
# SLH-DSA are built in; no provider needed). Runs entirely in a temp dir.
#
#   ./pqc_openssl.sh                       # uses `openssl` on PATH
#   OPENSSL=/opt/openssl-3.5/bin/openssl ./pqc_openssl.sh
set -euo pipefail
OPENSSL=${OPENSSL:-openssl}
ver=$("$OPENSSL" version | awk '{print $2}')
case "$ver" in
  3.[5-9]*|3.[1-9][0-9]*|[4-9]*) ;;
  *) echo "Need OpenSSL >= 3.5 (found $ver). See README for alternatives (oqs-provider)."; exit 1 ;;
esac
work=$(mktemp -d); trap 'rm -rf "$work"; kill %1 2>/dev/null || true' EXIT
cd "$work"
echo "== OpenSSL $ver, working in $work"

echo "== 1. ML-KEM-768 key encapsulation (replaces RSA key transport / ECDH)"
"$OPENSSL" genpkey -algorithm ML-KEM-768 -out kem.key
"$OPENSSL" pkey -in kem.key -pubout -out kem.pub
"$OPENSSL" pkeyutl -encap -inkey kem.pub -pubin -out ct.bin -secret ss_sender.bin
"$OPENSSL" pkeyutl -decap -inkey kem.key -in ct.bin -secret ss_receiver.bin
cmp -s ss_sender.bin ss_receiver.bin && echo "   shared secrets match ($(wc -c <ct.bin) byte ciphertext)"

echo "== 2. ML-DSA-65 signatures (replaces RSA-PSS / ECDSA)"
"$OPENSSL" genpkey -algorithm ML-DSA-65 -out sig.key
"$OPENSSL" pkey -in sig.key -pubout -out sig.pub
echo "release artifact" > msg.txt
"$OPENSSL" pkeyutl -sign -inkey sig.key -in msg.txt -out msg.sig
"$OPENSSL" pkeyutl -verify -pubin -inkey sig.pub -in msg.txt -sigfile msg.sig
echo "   signature is $(wc -c <msg.sig) bytes"

echo "== 3. SLH-DSA (hash-based, conservative choice for long-lived roots)"
"$OPENSSL" genpkey -algorithm SLH-DSA-SHA2-128s -out slh.key
"$OPENSSL" pkeyutl -sign -inkey slh.key -in msg.txt -out slh.sig
"$OPENSSL" pkeyutl -verify -inkey slh.key -in msg.txt -sigfile slh.sig
echo "   signature is $(wc -c <slh.sig) bytes"

echo "== 4. Fully post-quantum TLS 1.3: ML-DSA certificate + X25519MLKEM768 key exchange"
printf '[req]\ndistinguished_name=dn\n[dn]\n' > req.cnf   # self-contained; no system openssl.cnf needed
"$OPENSSL" req -config req.cnf -x509 -new -key sig.key -subj "/CN=localhost" \
  -addext "subjectAltName=DNS:localhost" -days 1 -out cert.pem
sigalg=$("$OPENSSL" x509 -in cert.pem -noout -text | awk '/Signature Algorithm/ {print $3; exit}')
echo "   certificate signature algorithm: $sigalg"
port=$((20000 + RANDOM % 20000))
"$OPENSSL" s_server -accept "$port" -cert cert.pem -key sig.key -tls1_3 \
  -groups X25519MLKEM768 -www -quiet >/dev/null 2>&1 &
sleep 1
out=$(echo | "$OPENSSL" s_client -connect "127.0.0.1:$port" -CAfile cert.pem \
  -groups X25519MLKEM768 -brief 2>&1 || true)
echo "$out" | grep -E "Protocol version|Negotiated TLS1.3 group|Peer signature type|Verification" | sed 's/^/   /' || {
  echo "   handshake failed:"; echo "$out" | sed 's/^/   /'; exit 1; }

echo "== 5. Inventory: which groups/algorithms does this OpenSSL offer?"
"$OPENSSL" list -kem-algorithms | awk 'tolower($0) ~ /ml-?kem/ {print "   " $0}'
