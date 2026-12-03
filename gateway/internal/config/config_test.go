package config

import "testing"

func TestValidate(t *testing.T) {
	valid := Config{
		Addr:      ":8080",
		QueryURL:  "http://query:8081",
		IngestURL: "http://ingest:8082",
		AuthURL:   "http://auth:8084",
	}
	if err := valid.Validate(); err != nil {
		t.Fatalf("valid config rejected: %v", err)
	}

	invalid := Config{
		Addr:      ":8080",
		QueryURL:  "query:8081",
		IngestURL: "http://ingest:8082",
		AuthURL:   "http://auth:8084",
	}
	if err := invalid.Validate(); err == nil {
		t.Fatal("invalid QUERY_URL accepted")
	}
}
