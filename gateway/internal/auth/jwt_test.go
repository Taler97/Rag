package auth

import (
	"errors"
	"testing"
	"time"

	"github.com/golang-jwt/jwt/v5"
)

const (
	testSecret   = "unit-test-secret-0123456789abcdef"
	testIssuer   = "rag-auth"
	testAudience = "rag-demo"
)

func signer(t *testing.T) *Verifier {
	t.Helper()
	return NewVerifier(testSecret, testIssuer, testAudience)
}

func token(t *testing.T, claims jwt.MapClaims, opts ...jwt.SigningMethod) string {
	t.Helper()
	var method jwt.SigningMethod = jwt.SigningMethodHS256
	if len(opts) > 0 {
		method = opts[0]
	}
	signed, err := jwt.NewWithClaims(method, claims).SignedString([]byte(testSecret))
	if err != nil {
		t.Fatalf("签发失败: %v", err)
	}
	return signed
}

func validClaims() jwt.MapClaims {
	now := time.Now()
	return jwt.MapClaims{
		"sub":   "user_1",
		"email": "a@b.com",
		"iss":   testIssuer,
		"aud":   testAudience,
		"iat":   now.Unix(),
		"exp":   now.Add(10 * time.Minute).Unix(),
		"type":  "access",
	}
}

func TestVerifyAcceptsValidToken(t *testing.T) {
	claims, err := signer(t).Verify(token(t, validClaims()))
	if err != nil {
		t.Fatalf("应通过，实际 %v", err)
	}
	if claims.Subject != "user_1" || claims.Email != "a@b.com" {
		t.Fatalf("claims 不对: %+v", claims)
	}
}

func TestVerifyRejectsExpiredToken(t *testing.T) {
	claims := validClaims()
	claims["iat"] = time.Now().Add(-2 * time.Hour).Unix()
	claims["exp"] = time.Now().Add(-time.Minute).Unix()

	if _, err := signer(t).Verify(token(t, claims)); !errors.Is(err, ErrInvalid) {
		t.Fatalf("过期 token 应返回 ErrInvalid，实际 %v", err)
	}
}

func TestVerifyRejectsWrongIssuer(t *testing.T) {
	claims := validClaims()
	claims["iss"] = "evil"

	if _, err := signer(t).Verify(token(t, claims)); !errors.Is(err, ErrInvalid) {
		t.Fatalf("issuer 不对应返回 ErrInvalid，实际 %v", err)
	}
}

func TestVerifyRejectsWrongAudience(t *testing.T) {
	claims := validClaims()
	claims["aud"] = "other"

	if _, err := signer(t).Verify(token(t, claims)); !errors.Is(err, ErrInvalid) {
		t.Fatalf("audience 不对应返回 ErrInvalid，实际 %v", err)
	}
}

func TestVerifyRejectsAlgNone(t *testing.T) {
	claims := validClaims()
	unsigned, err := jwt.NewWithClaims(jwt.SigningMethodNone, claims).
		SignedString(jwt.UnsafeAllowNoneSignatureType)
	if err != nil {
		t.Fatalf("构造未签名 token 失败: %v", err)
	}

	if _, err := signer(t).Verify(unsigned); !errors.Is(err, ErrInvalid) {
		t.Fatalf("alg=none 应被拒绝，实际 %v", err)
	}
}

func TestVerifyRejectsRefreshTokenAsAccess(t *testing.T) {
	claims := validClaims()
	claims["type"] = "refresh"

	if _, err := signer(t).Verify(token(t, claims)); !errors.Is(err, ErrWrongType) {
		t.Fatalf("refresh token 应返回 ErrWrongType，实际 %v", err)
	}
}

func TestVerifyRejectsWrongSecret(t *testing.T) {
	claims := validClaims()
	signed, err := jwt.NewWithClaims(jwt.SigningMethodHS256, claims).
		SignedString([]byte("another-secret-0123456789abcdef"))
	if err != nil {
		t.Fatalf("签发失败: %v", err)
	}

	if _, err := signer(t).Verify(signed); !errors.Is(err, ErrInvalid) {
		t.Fatalf("签名不对应返回 ErrInvalid，实际 %v", err)
	}
}

func TestDisabledVerifier(t *testing.T) {
	var disabled *Verifier = NewVerifier("", testIssuer, testAudience)
	if disabled != nil {
		t.Fatal("空密钥应返回 nil")
	}
	if _, err := disabled.Verify("whatever"); !errors.Is(err, ErrDisabled) {
		t.Fatalf("应返回 ErrDisabled，实际 %v", err)
	}
}
