"""traceRag 演示站 BFF：静态页面 + Auth/Query 同源代理。"""

from __future__ import annotations

import os
import time
from collections import defaultdict, deque
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

AUTH_URL = os.environ.get("DEMO_AUTH_URL", "http://127.0.0.1:8084").rstrip("/")
QUERY_URL = os.environ.get("DEMO_QUERY_URL", "http://127.0.0.1:8081").rstrip("/")
ASK_PER_MINUTE = int(os.environ.get("DEMO_ASK_PER_MINUTE", "20"))
MAX_QUESTION = int(os.environ.get("DEMO_MAX_QUESTION_CHARS", "500"))
STATIC_DIR = Path(__file__).parent / "static"

app = FastAPI(title="traceRag Demo", version="0.1.0")
_ask_buckets: dict[str, deque[float]] = defaultdict(deque)


def _ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _check_ask_limit(ip: str) -> None:
    now = time.time()
    bucket = _ask_buckets[ip]
    while bucket and now - bucket[0] > 60:
        bucket.popleft()
    if len(bucket) >= ASK_PER_MINUTE:
        raise HTTPException(status_code=429, detail="提问过于频繁，请稍后再试")
    bucket.append(now)


async def _proxy_auth(request: Request, path: str) -> Response:
    body = await request.body()
    headers = {"content-type": request.headers.get("content-type", "application/json")}
    async with httpx.AsyncClient(timeout=30.0) as client:
        upstream = await client.post(f"{AUTH_URL}{path}", content=body, headers=headers)
    return Response(
        content=upstream.content,
        status_code=upstream.status_code,
        media_type=upstream.headers.get("content-type", "application/json"),
    )


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "demo"}


@app.post("/api/auth/register/code")
async def register_code(request: Request) -> Response:
    return await _proxy_auth(request, "/v1/auth/register/code")


@app.post("/api/auth/register")
async def register(request: Request) -> Response:
    return await _proxy_auth(request, "/v1/auth/register")


@app.get("/api/auth/captcha")
async def captcha() -> Response:
    async with httpx.AsyncClient(timeout=15.0) as client:
        upstream = await client.get(f"{AUTH_URL}/v1/auth/captcha")
    return Response(
        content=upstream.content,
        status_code=upstream.status_code,
        media_type=upstream.headers.get("content-type", "application/json"),
    )


@app.post("/api/auth/login")
async def login(request: Request) -> Response:
    return await _proxy_auth(request, "/v1/auth/login")


@app.post("/api/auth/refresh")
async def refresh(request: Request) -> Response:
    return await _proxy_auth(request, "/v1/auth/refresh")


@app.get("/api/me")
async def me(request: Request) -> Response:
    auth = request.headers.get("authorization", "")
    async with httpx.AsyncClient(timeout=15.0) as client:
        upstream = await client.get(f"{AUTH_URL}/v1/auth/me", headers={"Authorization": auth})
    return Response(
        content=upstream.content,
        status_code=upstream.status_code,
        media_type=upstream.headers.get("content-type", "application/json"),
    )


@app.get("/api/documents")
async def documents() -> Response:
    async with httpx.AsyncClient(timeout=20.0) as client:
        upstream = await client.get(f"{QUERY_URL}/v1/documents")
    return Response(
        content=upstream.content,
        status_code=upstream.status_code,
        media_type=upstream.headers.get("content-type", "application/json"),
    )


@app.post("/api/ask")
async def ask(request: Request) -> JSONResponse:
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="请先登录")
    _check_ask_limit(_ip(request))
    try:
        payload = await request.json()
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="请求 JSON 无效") from exc
    query = str(payload.get("query", "")).strip()
    if not query or len(query) > MAX_QUESTION:
        raise HTTPException(status_code=422, detail=f"问题长度需在 1..{MAX_QUESTION} 之间")

    async with httpx.AsyncClient(timeout=120.0) as client:
        current = await client.get(f"{AUTH_URL}/v1/auth/me", headers={"Authorization": auth})
        if current.status_code != 200:
            raise HTTPException(status_code=401, detail="登录已过期")
        try:
            upstream = await client.post(
                f"{QUERY_URL}/v1/query", json={"query": query, "top_k": 8}
            )
        except httpx.HTTPError as exc:
            raise HTTPException(status_code=503, detail="查询服务暂不可用") from exc
    if upstream.status_code != 200:
        raise HTTPException(status_code=502, detail="查询失败")
    return JSONResponse(content=upstream.json())


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
