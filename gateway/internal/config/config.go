package config

import (
	"fmt"
	"net/url"
	"os"
)

// Config 是 Gateway 的运行配置，全部来自环境变量。
type Config struct {
	Addr      string
	QueryURL  string
	IngestURL string
	AuthURL   string
	APIKey    string
}

func Load() Config {
	return Config{
		Addr:      getenv("GATEWAY_ADDR", ":8080"),
		QueryURL:  getenv("QUERY_URL", "http://127.0.0.1:8081"),
		IngestURL: getenv("INGEST_URL", "http://127.0.0.1:8082"),
		AuthURL:   getenv("AUTH_URL", "http://127.0.0.1:8084"),
		APIKey:    os.Getenv("GATEWAY_API_KEY"),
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
	return nil
}

func getenv(key, fallback string) string {
	if value := os.Getenv(key); value != "" {
		return value
	}
	return fallback
}
