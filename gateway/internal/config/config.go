package config

import (
	"fmt"
	"net/url"
	"os"
	"strconv"
)

// Config 是 Gateway 的运行配置，全部来自环境变量。
type Config struct {
	Addr           string
	QueryURL       string
	IngestURL      string
	AuthURL        string
	APIKey         string
	RateLimitRPS   float64
	RateLimitBurst int
	// JWTSecret 与 auth 服务共享；为空表示不校验 Bearer token。
	JWTSecret   string
	JWTIssuer   string
	JWTAudience string
}

func Load() Config {
	return Config{
		Addr:           getenv("GATEWAY_ADDR", ":8080"),
		QueryURL:       getenv("QUERY_URL", "http://127.0.0.1:8081"),
		IngestURL:      getenv("INGEST_URL", "http://127.0.0.1:8082"),
		AuthURL:        getenv("AUTH_URL", "http://127.0.0.1:8084"),
		APIKey:         os.Getenv("GATEWAY_API_KEY"),
		RateLimitRPS:   getfloat("GATEWAY_RATE_LIMIT_RPS", 5),
		RateLimitBurst: getint("GATEWAY_RATE_LIMIT_BURST", 10),
		JWTSecret:      os.Getenv("GATEWAY_JWT_SECRET"),
		JWTIssuer:      getenv("GATEWAY_JWT_ISSUER", "rag-auth"),
		JWTAudience:    getenv("GATEWAY_JWT_AUDIENCE", "rag-demo"),
	}
}

func (c Config) Validate() error {
	if c.Addr == "" {
		return fmt.Errorf("GATEWAY_ADDR 不能为空")
	}
	for name, raw := range map[string]string{
		"QUERY_URL":  c.QueryURL,
		"INGEST_URL": c.IngestURL,
		"AUTH_URL":   c.AuthURL,
	} {
		u, err := url.Parse(raw)
		if err != nil || u.Scheme == "" || u.Host == "" {
			return fmt.Errorf("%s 不是合法 URL: %q", name, raw)
		}
	}
	if c.RateLimitRPS < 0 {
		return fmt.Errorf("GATEWAY_RATE_LIMIT_RPS 不能为负: %v", c.RateLimitRPS)
	}
	if c.RateLimitBurst < 0 {
		return fmt.Errorf("GATEWAY_RATE_LIMIT_BURST 不能为负: %d", c.RateLimitBurst)
	}
	return nil
}

func getenv(key, fallback string) string {
	if value := os.Getenv(key); value != "" {
		return value
	}
	return fallback
}

func getfloat(key string, fallback float64) float64 {
	raw := os.Getenv(key)
	if raw == "" {
		return fallback
	}
	value, err := strconv.ParseFloat(raw, 64)
	if err != nil {
		return fallback
	}
	return value
}

func getint(key string, fallback int) int {
	raw := os.Getenv(key)
	if raw == "" {
		return fallback
	}
	value, err := strconv.Atoi(raw)
	if err != nil {
		return fallback
	}
	return value
}
