// Package auth 校验 auth 服务签发的 access token。
//
// 只做一件事：用共享密钥验签 HS256，并把 claims 交给上层。
// 签发（含刷新令牌、验证码）仍然只在 auth 服务里，网关不做任何身份生命周期逻辑。
package auth

import (
	"errors"
	"fmt"

	"github.com/golang-jwt/jwt/v5"
)

var (
	// ErrDisabled 表示未配置密钥，验签被关闭。
	ErrDisabled = errors.New("jwt 校验未启用")
	// ErrInvalid 表示 token 无效（签名、时间、issuer/audience 任一不通过）。
	ErrInvalid = errors.New("token 无效")
	// ErrWrongType 表示 token 不是 access token（例如把 refresh token 当访问凭证）。
	ErrWrongType = errors.New("token 类型错误")
)

// Claims 是 auth 服务签发的 access token 的业务字段。
type Claims struct {
	Email string `json:"email"`
	Type  string `json:"type"`
	jwt.RegisteredClaims
}

// Verifier 持有验签所需的共享密钥与签发方标识。
type Verifier struct {
	secret   []byte
	issuer   string
	audience string
}

// NewVerifier 构造验签器；secret 为空时返回 nil，表示不启用 JWT 校验。
func NewVerifier(secret, issuer, audience string) *Verifier {
	if secret == "" {
		return nil
	}
	return &Verifier{secret: []byte(secret), issuer: issuer, audience: audience}
}

// Verify 校验 token；nil 接收者返回 ErrDisabled。
func (v *Verifier) Verify(token string) (*Claims, error) {
	if v == nil {
		return nil, ErrDisabled
	}
	claims := &Claims{}
	parsed, err := jwt.ParseWithClaims(
		token,
		claims,
		func(*jwt.Token) (any, error) { return v.secret, nil },
		// 算法白名单：拒绝 alg=none 与任何非 HS256 的替身
		jwt.WithValidMethods([]string{"HS256"}),
		jwt.WithIssuer(v.issuer),
		jwt.WithAudience(v.audience),
		jwt.WithExpirationRequired(),
		jwt.WithIssuedAt(),
	)
	if err != nil {
		return nil, fmt.Errorf("%w: %v", ErrInvalid, err)
	}
	if !parsed.Valid {
		return nil, ErrInvalid
	}
	if claims.Type != "access" {
		return nil, ErrWrongType
	}
	if claims.Subject == "" {
		return nil, fmt.Errorf("%w: 缺少 sub", ErrInvalid)
	}
	return claims, nil
}
