package main

import (
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/tls"
	"crypto/x509"
	"crypto/x509/pkix"
	"fmt"
	"io"
	"math/big"
	"net"
	"time"
)

// tlsDemo starts a local TLS 1.3 server that ONLY accepts the post-quantum
// hybrid key exchange X25519MLKEM768, then connects two clients:
//   - a default Go 1.24+ client (offers X25519MLKEM768 by default): succeeds
//   - a client restricted to classical X25519: rejected
//
// Note what this does and doesn't protect. The KEY EXCHANGE is quantum-resistant,
// which defeats "harvest now, decrypt later". The certificate signature is
// still ECDSA. That's fine today, since forging a signature needs a quantum
// computer at handshake time, but PQ certificates (ML-DSA) are the next step.
func tlsDemo() error {
	cert, pool, err := selfSigned()
	if err != nil {
		return err
	}
	ln, err := tls.Listen("tcp", "127.0.0.1:0", &tls.Config{
		Certificates:     []tls.Certificate{cert},
		MinVersion:       tls.VersionTLS13,
		CurvePreferences: []tls.CurveID{tls.X25519MLKEM768},
	})
	if err != nil {
		return err
	}
	defer ln.Close()
	go func() {
		for {
			c, err := ln.Accept()
			if err != nil {
				return
			}
			go func(c net.Conn) {
				defer c.Close()
				if err := c.(*tls.Conn).Handshake(); err == nil {
					io.WriteString(c, "hello over a post-quantum key exchange\n")
				}
			}(c)
		}
	}()

	try := func(label string, curves []tls.CurveID) {
		conn, err := tls.Dial("tcp", ln.Addr().String(), &tls.Config{
			RootCAs: pool, ServerName: "localhost", CurvePreferences: curves,
		})
		if err != nil {
			fmt.Printf("%-34s REJECTED (%v)\n", label, err)
			return
		}
		defer conn.Close()
		msg, _ := io.ReadAll(conn)
		fmt.Printf("%-34s OK, TLS 1.3, server says: %s", label, msg)
	}
	try("default Go client (PQ hybrid):", nil)
	try("classical-only client (X25519):", []tls.CurveID{tls.X25519})
	return nil
}

func selfSigned() (tls.Certificate, *x509.CertPool, error) {
	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		return tls.Certificate{}, nil, err
	}
	tmpl := &x509.Certificate{
		SerialNumber: big.NewInt(1),
		Subject:      pkix.Name{CommonName: "localhost"},
		DNSNames:     []string{"localhost"},
		NotBefore:    time.Now().Add(-time.Hour),
		NotAfter:     time.Now().Add(time.Hour),
		KeyUsage:     x509.KeyUsageDigitalSignature,
		ExtKeyUsage:  []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth},
	}
	der, err := x509.CreateCertificate(rand.Reader, tmpl, tmpl, &key.PublicKey, key)
	if err != nil {
		return tls.Certificate{}, nil, err
	}
	parsed, _ := x509.ParseCertificate(der)
	pool := x509.NewCertPool()
	pool.AddCert(parsed)
	return tls.Certificate{Certificate: [][]byte{der}, PrivateKey: key}, pool, nil
}
