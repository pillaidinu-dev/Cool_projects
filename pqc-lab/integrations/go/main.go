// Production-library examples using only Go's standard library (Go 1.24+):
//
//	go run . kem      ML-KEM-768 key exchange with crypto/mlkem
//	go run . hybrid   X25519 + ML-KEM-768 hybrid key exchange (recommended pattern)
//	go run . tls      TLS 1.3 handshake that requires the X25519MLKEM768 hybrid group
//	go run . interop  helper used by ../../tests to cross-check the Python implementation
package main

import (
	"crypto/ecdh"
	"crypto/hkdf"
	"crypto/mlkem"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"os"
)

func main() {
	cmd := "kem"
	if len(os.Args) > 1 {
		cmd = os.Args[1]
	}
	var err error
	switch cmd {
	case "kem":
		err = kemDemo()
	case "hybrid":
		err = hybridDemo()
	case "tls":
		err = tlsDemo()
	case "interop":
		err = interop(os.Args[2:])
	default:
		err = fmt.Errorf("unknown command %q (want kem|hybrid|tls|interop)", cmd)
	}
	if err != nil {
		fmt.Fprintln(os.Stderr, "error:", err)
		os.Exit(1)
	}
}

// kemDemo: the minimal ML-KEM flow.
func kemDemo() error {
	// Receiver (Alice) makes a key pair and publishes the encapsulation key.
	dk, err := mlkem.GenerateKey768()
	if err != nil {
		return err
	}
	ekBytes := dk.EncapsulationKey().Bytes()

	// Sender (Bob) parses it and encapsulates a fresh shared key.
	ek, err := mlkem.NewEncapsulationKey768(ekBytes)
	if err != nil {
		return err
	}
	bobKey, ciphertext := ek.Encapsulate()

	// Alice decapsulates the ciphertext and gets the same 32-byte key.
	aliceKey, err := dk.Decapsulate(ciphertext)
	if err != nil {
		return err
	}
	fmt.Printf("ML-KEM-768: ek=%dB ct=%dB key=%x... match=%v\n",
		len(ekBytes), len(ciphertext), aliceKey[:8], string(aliceKey) == string(bobKey))
	fmt.Printf("Store just the 64-byte seed as the private key: dk.Bytes() = %d bytes\n", len(dk.Bytes()))
	return nil
}

// hybridDemo: combine a classical and a post-quantum KEM so the session is
// safe if EITHER holds. This is the construction TLS's X25519MLKEM768 uses in
// spirit. (TLS concatenates the two secrets into its own key schedule; here we
// feed them, plus both public transcripts, into HKDF.)
func hybridDemo() error {
	// Alice's long-lived (or per-session) key pairs.
	aliceX, err := ecdh.X25519().GenerateKey(rand.Reader)
	if err != nil {
		return err
	}
	aliceML, err := mlkem.GenerateKey768()
	if err != nil {
		return err
	}

	// Bob: ephemeral X25519 + ML-KEM encapsulation against Alice's public keys.
	bobX, err := ecdh.X25519().GenerateKey(rand.Reader)
	if err != nil {
		return err
	}
	ssX_bob, err := bobX.ECDH(aliceX.PublicKey())
	if err != nil {
		return err
	}
	ssML_bob, ct := aliceML.EncapsulationKey().Encapsulate()
	bobKey, err := combine(ssML_bob, ssX_bob, ct, bobX.PublicKey().Bytes(),
		aliceML.EncapsulationKey().Bytes(), aliceX.PublicKey().Bytes())
	if err != nil {
		return err
	}

	// Alice receives (bobX public key, ct) and derives the same key.
	ssX_alice, err := aliceX.ECDH(bobX.PublicKey())
	if err != nil {
		return err
	}
	ssML_alice, err := aliceML.Decapsulate(ct)
	if err != nil {
		return err
	}
	aliceKey, err := combine(ssML_alice, ssX_alice, ct, bobX.PublicKey().Bytes(),
		aliceML.EncapsulationKey().Bytes(), aliceX.PublicKey().Bytes())
	if err != nil {
		return err
	}
	fmt.Printf("hybrid X25519+ML-KEM-768 session key %x... match=%v\n",
		aliceKey[:8], string(aliceKey) == string(bobKey))
	fmt.Printf("bytes on the wire from Bob: %d (X25519 32 + ML-KEM ct %d)\n",
		len(bobX.PublicKey().Bytes())+len(ct), len(ct))
	return nil
}

// combine binds both shared secrets AND the public values that produced them
// into one key, so neither component can be swapped out by an attacker.
func combine(ssPQ, ssClassical, ct, ephX, ekML, pkX []byte) ([]byte, error) {
	ikm := append(append([]byte{}, ssPQ...), ssClassical...)
	info := []byte("pqc-lab hybrid v1")
	for _, part := range [][]byte{ct, ephX, ekML, pkX} {
		info = append(info, part...)
	}
	return hkdf.Key(sha256.New, ikm, nil, string(info), 32)
}

// interop exposes deterministic primitives so tests can compare implementations.
//
//	interop keygen <seed-hex>             -> prints ek hex
//	interop encaps <ek-hex>               -> prints "<ct-hex> <key-hex>"
//	interop decaps <seed-hex> <ct-hex>    -> prints key hex
func interop(args []string) error {
	if len(args) < 2 {
		return fmt.Errorf("usage: interop keygen|encaps|decaps ...")
	}
	arg1, err := hex.DecodeString(args[1])
	if err != nil {
		return err
	}
	switch args[0] {
	case "keygen":
		dk, err := mlkem.NewDecapsulationKey768(arg1)
		if err != nil {
			return err
		}
		fmt.Println(hex.EncodeToString(dk.EncapsulationKey().Bytes()))
	case "encaps":
		ek, err := mlkem.NewEncapsulationKey768(arg1)
		if err != nil {
			return err
		}
		key, ct := ek.Encapsulate()
		fmt.Println(hex.EncodeToString(ct), hex.EncodeToString(key))
	case "decaps":
		if len(args) < 3 {
			return fmt.Errorf("decaps needs seed and ciphertext")
		}
		dk, err := mlkem.NewDecapsulationKey768(arg1)
		if err != nil {
			return err
		}
		ct, err := hex.DecodeString(args[2])
		if err != nil {
			return err
		}
		key, err := dk.Decapsulate(ct)
		if err != nil {
			return err
		}
		fmt.Println(hex.EncodeToString(key))
	default:
		return fmt.Errorf("unknown interop op %q", args[0])
	}
	return nil
}
