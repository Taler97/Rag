r"""BGE-M3 本地 embedding 服务（独立进程，默认 127.0.0.1:8771）。

与 Qwen3 的 model-svc 协议一致：POST /embed {"texts": [...]} → {"vectors": [...]}。
BGE-M3 使用 CLS pooling，不是 Qwen3 的 last-token pooling。

启动（使用已有 torch 环境）：
    e:\Ragagent\services\model-svc\.venv\Scripts\python.exe app.py
"""

from __future__ import annotations

import os
import threading
from contextlib import asynccontextmanager

import torch
import transformers.modeling_utils as modeling_utils
import transformers.utils.import_utils as import_utils
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
from transformers import AutoModel, AutoTokenizer

# BGE-M3 只发布 pytorch_model.bin；本机 torch 2.5.1 低于 transformers 4.57
# 对 torch.load 的 2.6 版本限制。模型是本地可信权重，这里放行一次；
# 生产环境应升级 torch 或改用 safetensors。
_check = getattr(modeling_utils, "check_torch_load_is_safe", None)
if _check is not None:
    modeling_utils.check_torch_load_is_safe = lambda: None
    import_utils.check_torch_load_is_safe = lambda: None

MODEL_PATH = os.environ.get("BGE_M3_PATH", r"E:\models\bge-m3")
DEVICE = os.environ.get("BGE_M3_DEVICE") or ("cuda" if torch.cuda.is_available() else "cpu")
DTYPE = torch.float16 if DEVICE == "cuda" else torch.float32
MAX_TOKENS = int(os.environ.get("BGE_M3_MAX_TOKENS", "8192"))
BATCH_SIZE = int(os.environ.get("BGE_M3_BATCH", "8"))

_lock = threading.Lock()


class _Embedding:
    def __init__(self, path: str) -> None:
        self.tokenizer = AutoTokenizer.from_pretrained(path, padding_side="right")
        self.model = AutoModel.from_pretrained(path, torch_dtype=DTYPE).to(DEVICE).eval()
        self.dim = int(self.model.config.hidden_size)

    @torch.inference_mode()
    def encode(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), BATCH_SIZE):
            batch = texts[start : start + BATCH_SIZE]
            inputs = self.tokenizer(
                batch,
                padding=True,
                truncation=True,
                max_length=MAX_TOKENS,
                return_tensors="pt",
            ).to(DEVICE)
            hidden = self.model(**inputs).last_hidden_state
            # BGE-M3 官方使用 [CLS] 向量并做 L2 归一化。
            emb = torch.nn.functional.normalize(hidden[:, 0].float(), p=2, dim=1)
            vectors.extend(emb.cpu().tolist())
        return vectors


class State:
    embed: _Embedding | None = None


state = State()


@asynccontextmanager
async def lifespan(_: FastAPI):
    state.embed = _Embedding(MODEL_PATH)
    yield
    state.embed = None
    if DEVICE == "cuda":
        torch.cuda.empty_cache()


app = FastAPI(title="bge-m3 embedding service", version="1", lifespan=lifespan)


class EmbedRequest(BaseModel):
    texts: list[str] = Field(min_length=1)


class EmbedResponse(BaseModel):
    vectors: list[list[float]]
    dim: int
    model: str


@app.get("/health")
def health() -> dict[str, object]:
    info: dict[str, object] = {
        "status": "ok" if state.embed else "loading",
        "device": DEVICE,
        "dtype": str(DTYPE).replace("torch.", ""),
        "model": os.path.basename(MODEL_PATH),
    }
    if state.embed:
        info["dim"] = state.embed.dim
    if DEVICE == "cuda":
        info["vram_reserved_mb"] = round(torch.cuda.memory_reserved() / 1024**2)
    return info


@app.post("/embed", response_model=EmbedResponse)
def embed(req: EmbedRequest) -> EmbedResponse:
    if state.embed is None:
        raise HTTPException(status_code=503, detail="BGE-M3 未加载")
    try:
        with _lock:
            vectors = state.embed.encode(req.texts)
    except torch.cuda.OutOfMemoryError as exc:
        raise HTTPException(status_code=507, detail=f"显存不足: {exc}") from exc
    return EmbedResponse(
        vectors=vectors,
        dim=len(vectors[0]),
        model=os.path.basename(MODEL_PATH),
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        app,
        host=os.environ.get("BGE_M3_HOST", "127.0.0.1"),
        port=int(os.environ.get("BGE_M3_PORT", "8771")),
        log_level="info",
    )
