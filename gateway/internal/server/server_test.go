package server

import (
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/golang-jwt/jwt/v5"

	"rag/gateway/internal/config"
)

func testLogger() *slog.Logger {
	return slog.New(slog.NewTextHandler(io.Discard, nil))
}

func testConfig(t *testing.T, queryURL, ingestURL, apiKey string) config.Config {
	t.Helper()
	cfg := config.Config{
		Addr:      ":0",
		QueryURL:  queryURL,
		IngestURL: ingestURL,
		AuthURL:   "http://127.0.0.1:3",
		APIKey:    apiKey,
	}
	if err := cfg.Validate(); err != nil {
		t.Fatalf("config invalid: %v", err)
	}
	return cfg
}

func TestHealth(t *testing.T) {
	cfg := testConfig(t, "http://127.0.0.1:1", "http://127.0.0.1:2", "")
	srv := httptest.NewServer(New(cfg, testLogger()))
	defer srv.Close()

	resp, err := http.Get(srv.URL + "/health")
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("status = %d", resp.StatusCode)
	}
	body, _ := io.ReadAll(resp.Body)
	if !strings.Contains(string(body), `"ok"`) {
		t.Fatalf("body = %s", body)
	}
	if resp.Header.Get("X-Request-ID") == "" {
		t.Fatal("missing X-Request-ID")
	}
}

func TestAPIKeyAndProxy(t *testing.T) {
	var gotPath string
	backend := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		gotPath = r.URL.Path
		w.WriteHeader(http.StatusOK)
		_, _ = w.Write([]byte("query-ok"))
	}))
	defer backend.Close()

	cfg := testConfig(t, backend.URL, backend.URL, "secret")
	srv := httptest.NewServer(New(cfg, testLogger()))
	defer srv.Close()

	resp, err := http.Get(srv.URL + "/v1/query")
	if err != nil {
		t.Fatal(err)
	}
	resp.Body.Close()
	if resp.StatusCode != http.StatusUnauthorized {
		t.Fatalf("without key status = %d", resp.StatusCode)
	}

	req, _ := http.NewRequest(http.MethodGet, srv.URL+"/v1/query", nil)
	req.Header.Set("X-API-Key", "secret")
	resp, err = http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("with key status = %d", resp.StatusCode)
	}
	if gotPath != "/v1/query" {
		t.Fatalf("upstream path = %q", gotPath)
	}
}

func TestIngestProxyPreservesPath(t *testing.T) {
	var gotPath string
	backend := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		gotPath = r.URL.Path
		w.WriteHeader(http.StatusAccepted)
	}))
	defer backend.Close()

	cfg := testConfig(t, backend.URL, backend.URL, "")
	srv := httptest.NewServer(New(cfg, testLogger()))
	defer srv.Close()

	resp, err := http.Get(srv.URL + "/v1/jobs/123")
	if err != nil {
		t.Fatal(err)
	}
	resp.Body.Close()
	if resp.StatusCode != http.StatusAccepted {
		t.Fatalf("status = %d", resp.StatusCode)
	}
	if gotPath != "/v1/jobs/123" {
		t.Fatalf("upstream path = %q", gotPath)
	}
}

func TestAuthProxyBypassesAPIKey(t *testing.T) {
	var gotPath string
	backend := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		gotPath = r.URL.Path
		w.WriteHeader(http.StatusOK)
		_, _ = w.Write([]byte("auth-ok"))
	}))
	defer backend.Close()

	cfg := testConfig(t, "http://127.0.0.1:1", "http://127.0.0.1:2", "secret")
	cfg.AuthURL = backend.URL
	srv := httptest.NewServer(New(cfg, testLogger()))
	defer srv.Close()

	resp, err := http.Get(srv.URL + "/v1/auth/health")
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("status = %d", resp.StatusCode)
	}
	if gotPath != "/v1/auth/health" {
		t.Fatalf("upstream path = %q", gotPath)
	}
}

func TestRateLimitReturns429(t *testing.T) {
	backend := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusOK)
	}))
	defer backend.Close()

	cfg := testConfig(t, backend.URL, backend.URL, "secret")
	cfg.RateLimitRPS = 0.5 // 2 秒才补一个令牌，测试期间不会被补满
	cfg.RateLimitBurst = 1
	srv := httptest.NewServer(New(cfg, testLogger()))
	defer srv.Close()

	call := func() *http.Response {
		req, _ := http.NewRequest(http.MethodPost, srv.URL+"/v1/query", nil)
		req.Header.Set("X-API-Key", "secret")
		resp, err := http.DefaultClient.Do(req)
		if err != nil {
			t.Fatal(err)
		}
		return resp
	}

	first := call()
	first.Body.Close()
	if first.StatusCode != http.StatusOK {
		t.Fatalf("首个请求应放行，实际 %d", first.StatusCode)
	}

	second := call()
	second.Body.Close()
	if second.StatusCode != http.StatusTooManyRequests {
		t.Fatalf("超限应返回 429，实际 %d", second.StatusCode)
	}
	if second.Header.Get("Retry-After") == "" {
		t.Fatal("429 响应缺 Retry-After")
	}
}

func TestHealthIsExemptFromRateLimit(t *testing.T) {
	cfg := testConfig(t, "http://127.0.0.1:1", "http://127.0.0.1:2", "")
	cfg.RateLimitRPS = 0.5
	cfg.RateLimitBurst = 1
	srv := httptest.NewServer(New(cfg, testLogger()))
	defer srv.Close()

	for i := 0; i < 5; i++ {
		resp, err := http.Get(srv.URL + "/health")
		if err != nil {
			t.Fatal(err)
		}
		resp.Body.Close()
		if resp.StatusCode != http.StatusOK {
			t.Fatalf("第 %d 次 /health 应 200，实际 %d", i+1, resp.StatusCode)
		}
	}
}

func TestUnauthorizedDoesNotConsumeTokens(t *testing.T) {
	backend := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusOK)
	}))
	defer backend.Close()

	cfg := testConfig(t, backend.URL, backend.URL, "secret")
	cfg.RateLimitRPS = 0.5
	cfg.RateLimitBurst = 1
	srv := httptest.NewServer(New(cfg, testLogger()))
	defer srv.Close()

	// 鉴权在最外层：无 key 的请求烧的是 401，不该占用合法调用方的配额。
	for i := 0; i < 3; i++ {
		resp, err := http.Post(srv.URL+"/v1/query", "application/json", nil)
		if err != nil {
			t.Fatal(err)
		}
		resp.Body.Close()
		if resp.StatusCode != http.StatusUnauthorized {
			t.Fatalf("无 key 应 401，实际 %d", resp.StatusCode)
		}
	}

	req, _ := http.NewRequest(http.MethodPost, srv.URL+"/v1/query", nil)
	req.Header.Set("X-API-Key", "secret")
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("合法请求被无 key 请求拖累，实际 %d", resp.StatusCode)
	}
}

const testJWTSecret = "unit-test-secret-0123456789abcdef"

func bearerConfig(t *testing.T, backend string) config.Config {
	t.Helper()
	cfg := testConfig(t, backend, backend, "secret")
	cfg.JWTSecret = testJWTSecret
	cfg.JWTIssuer = "rag-auth"
	cfg.JWTAudience = "rag-demo"
	return cfg
}

func bearerToken(t *testing.T) string {
	t.Helper()
	now := time.Now()
	claims := jwt.MapClaims{
		"sub":   "user_1",
		"email": "a@b.com",
		"iss":   "rag-auth",
		"aud":   "rag-demo",
		"iat":   now.Unix(),
		"exp":   now.Add(10 * time.Minute).Unix(),
		"type":  "access",
	}
	signed, err := jwt.NewWithClaims(jwt.SigningMethodHS256, claims).
		SignedString([]byte(testJWTSecret))
	if err != nil {
		t.Fatal(err)
	}
	return signed
}

func TestBearerJWTIsAccepted(t *testing.T) {
	backend := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusOK)
	}))
	defer backend.Close()

	srv := httptest.NewServer(New(bearerConfig(t, backend.URL), testLogger()))
	defer srv.Close()

	req, _ := http.NewRequest(http.MethodPost, srv.URL+"/v1/query", nil)
	req.Header.Set("Authorization", "Bearer "+bearerToken(t))
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("合法 JWT 应放行，实际 %d", resp.StatusCode)
	}
}

func TestInvalidBearerJWTIsRejected(t *testing.T) {
	backend := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusOK)
	}))
	defer backend.Close()

	srv := httptest.NewServer(New(bearerConfig(t, backend.URL), testLogger()))
	defer srv.Close()

	valid := bearerToken(t)
	for _, header := range []string{
		"Bearer not-a-token",
		"Bearer " + valid[:20],
		"Basic abc",
		"",
	} {
		req, _ := http.NewRequest(http.MethodPost, srv.URL+"/v1/query", nil)
		if header != "" {
			req.Header.Set("Authorization", header)
		}
		resp, err := http.DefaultClient.Do(req)
		if err != nil {
			t.Fatal(err)
		}
		resp.Body.Close()
		if resp.StatusCode != http.StatusUnauthorized {
			t.Fatalf("Authorization=%q 应 401，实际 %d", header, resp.StatusCode)
		}
	}
}

func TestAPIKeyStillWorksWhenJWTEnabled(t *testing.T) {
	backend := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusOK)
	}))
	defer backend.Close()

	srv := httptest.NewServer(New(bearerConfig(t, backend.URL), testLogger()))
	defer srv.Close()

	req, _ := http.NewRequest(http.MethodPost, srv.URL+"/v1/query", nil)
	req.Header.Set("X-API-Key", "secret")
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("API key 应继续可用，实际 %d", resp.StatusCode)
	}
}

func TestMetricsEndpoint(t *testing.T) {
	cfg := testConfig(t, "http://127.0.0.1:1", "http://127.0.0.1:2", "")
	srv := httptest.NewServer(New(cfg, testLogger()))
	defer srv.Close()

	healthResp, err := http.Get(srv.URL + "/health")
	if err != nil {
		t.Fatal(err)
	}
	healthResp.Body.Close()

	resp, err := http.Get(srv.URL + "/metrics")
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	body, _ := io.ReadAll(resp.Body)

	if resp.StatusCode != http.StatusOK {
		t.Fatalf("status = %d", resp.StatusCode)
	}
	if !strings.Contains(string(body), "tracerag_gateway_requests_total") {
		t.Fatalf("body = %s", body)
	}
	if !strings.Contains(string(body), `status="200"`) {
		t.Fatalf("缺少 200 计数: %s", body)
	}
}
