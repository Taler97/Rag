#!/usr/bin/env bash
set -euo pipefail

# 24/7 Eval API + Worker。镜像需包含 /app/migrations 与 config.example.yaml。
ENV_FILE=${RAG_EVAL_ENV:-/opt/rag-eval/.env}
IMAGE=${RAG_EVAL_IMAGE:-rag-eval:local}
NAME=${RAG_EVAL_NAME:-rag-eval}

docker rm -f "$NAME" 2>/dev/null || true
docker run -d \
  --name "$NAME" \
  --restart unless-stopped \
  --env-file "$ENV_FILE" \
  -p 127.0.0.1:8083:8083 \
  --memory=640m \
  --health-cmd "python -c 'import urllib.request; urllib.request.urlopen(\"http://127.0.0.1:8083/health\", timeout=5)'" \
  --health-interval=30s \
  --health-timeout=10s \
  --health-retries=3 \
  "$IMAGE" \
  sh -c 'uvicorn rag.eval.api:app --host 0.0.0.0 --port 8083 & python -m rag.eval.worker'

sleep 5
docker ps --filter "name=$NAME" --format '{{.Names}} {{.Status}} {{.Ports}}'
