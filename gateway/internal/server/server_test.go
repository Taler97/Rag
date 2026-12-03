package server

import (
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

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
