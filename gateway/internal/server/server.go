package server

import (
	"encoding/json"
	"log/slog"
	"net/http"
	"net/http/httputil"
	"net/url"
	"time"

	"rag/gateway/internal/auth"
	"rag/gateway/internal/config"
	"rag/gateway/internal/metrics"
	"rag/gateway/internal/middleware"
	"rag/gateway/internal/ratelimit"
)

// New 构建 Gateway 的 HTTP handler。
func New(cfg config.Config, logger *slog.Logger) http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /health", health)

	counters := metrics.New()
	mux.HandleFunc("GET /metrics", func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
		_, _ = w.Write([]byte(counters.Render()))
	})

	queryProxy := newProxy(cfg.QueryURL, logger)
	ingestProxy := newProxy(cfg.IngestURL, logger)
	authProxy := newProxy(cfg.AuthURL, logger)

	// Query 的业务指标（闸门分布、延迟、成本）由它自己暴露；这里转出去，
	// Prometheus 仍然只需要一个抓取目标。
	mux.Handle("/metrics/query", newProxy(cfg.QueryURL+"/metrics", logger))

	for _, path := range []string{"/v1/query", "/v1/feedback", "/v1/traces/"} {
		mux.Handle(path, queryProxy)
		if path != "/v1/traces/" {
			mux.Handle(path+"/", queryProxy)
		}
	}
	for _, path := range []string{"/v1/documents", "/v1/jobs/"} {
		mux.Handle(path, ingestProxy)
		if path != "/v1/jobs/" {
			mux.Handle(path+"/", ingestProxy)
		}
	}
	mux.Handle("/v1/auth/", authProxy)

	// 鉴权在最外层：未通过鉴权的请求直接 401，不消耗限流令牌。
	limiter := ratelimit.New(cfg.RateLimitRPS, cfg.RateLimitBurst, time.Now)
	verifier := auth.NewVerifier(cfg.JWTSecret, cfg.JWTIssuer, cfg.JWTAudience)
	handler := middleware.Auth(cfg.APIKey, verifier, middleware.RateLimit(limiter, mux))
	handler = middleware.Logger(logger, counters, handler)
	return middleware.RequestID(handler)
}

func health(w http.ResponseWriter, _ *http.Request) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	_ = json.NewEncoder(w).Encode(map[string]string{
		"status":  "ok",
		"service": "gateway",
	})
}

func newProxy(target string, logger *slog.Logger) http.Handler {
	u, err := url.Parse(target)
	if err != nil {
		panic(err)
	}
	proxy := httputil.NewSingleHostReverseProxy(u)
	// SSE 需要立即 flush，不能被 ReverseProxy 缓冲。
	proxy.FlushInterval = -1
	proxy.ErrorHandler = func(w http.ResponseWriter, r *http.Request, err error) {
		logger.Error("upstream_error",
			"path", r.URL.Path,
			"target", target,
			"error", err.Error(),
			"request_id", middleware.RequestIDFromContext(r.Context()),
		)
		w.Header().Set("Content-Type", "application/json; charset=utf-8")
		w.WriteHeader(http.StatusBadGateway)
		_, _ = w.Write([]byte(`{"error":"upstream unavailable"}`))
	}
	return proxy
}
