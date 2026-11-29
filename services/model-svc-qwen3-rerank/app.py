r"""Qwen3-Reranker-0.6B 本地精排服务（默认 127.0.0.1:8772）。

协议与 bge reranker 对齐：POST /rerank {query, documents, top_n}
→ {results: [{index, score}], model}。

Qwen3-Reranker 是 Qwen3ForCausalLM，不是分类头模型；它通过 yes/no 两个
token 的 logits 计算相关概率。实现按官方 README 的 Transformers 用法。
"""

from __future__ import annotations

import os
import threading
from contextlib import asynccontextmanager

import torch
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
from transformers import AutoModelForCausalLM, AutoTokenizer

MODEL_PATH = os.environ.get("QWEN3_RERANK_PATH", r"E:\models\Qwen3-Reranker-0.6B")
DEVICE = os.environ.get("QWEN3_RERANK_DEVICE") or (
    "cuda" if torch.cuda.is_available() else "cpu"
)
DTYPE = torch.float16 if DEVICE == "cuda" else torch.float32
BATCH_SIZE = int(os.environ.get("QWEN3_RERANK_BATCH", "8"))
MAX_LENGTH = int(os.environ.get("QWEN3_RERANK_MAX_TOKENS", "8192"))
INSTRUCTION = os.environ.get(
    "QWEN3_RERANK_INSTRUCTION",
    "Given a web search query, retrieve relevant passages that answer the query",
)

_lock = threading.Lock()


class _Reranker:
    def __init__(self, path: str) -> None:
        self.tokenizer = AutoTokenizer.from_pretrained(path, padding_side="left")
        self.model = (
            AutoModelForCausalLM.from_pretrained(path, dtype=DTYPE).to(DEVICE).eval()
        )
        self.true_id = self.tokenizer.convert_tokens_to_ids("yes")
        self.false_id = self.tokenizer.convert_tokens_to_ids("no")
        prefix = (
            "<|im_start|>system\n"
            "Judge whether the Document meets the requirements based on the Query "
            "and the Instruct provided. Note that the answer can only be \"yes\" or \"no\"."
            "<|im_end|>\n<|im_start|>user\n"
        )
        suffix = "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"
        self.prefix_tokens = self.tokenizer.encode(prefix, add_special_tokens=False)
        self.suffix_tokens = self.tokenizer.encode(suffix, add_special_tokens=False)
        self.budget = MAX_LENGTH - len(self.prefix_tokens) - len(self.suffix_tokens)

    def _format(self, query: str, doc: str) -> str:
        return (
            f"<Instruct>: {INSTRUCTION}\n<Query>: {query}\n<Document>: {doc}"
        )

    @torch.inference_mode()
    def score(self, query: str, documents: list[str]) -> list[float]:
        scores: list[float] = []
        for start in range(0, len(documents), BATCH_SIZE):
            batch = documents[start : start + BATCH_SIZE]
            pairs = [self._format(query, doc) for doc in batch]
            inputs = self.tokenizer(
                pairs,
                padding=False,
                truncation="longest_first",
                return_attention_mask=False,
                max_length=self.budget,
            )
            for index, ids in enumerate(inputs["input_ids"]):
                inputs["input_ids"][index] = (
                    self.prefix_tokens + ids + self.suffix_tokens
                )
            inputs = self.tokenizer.pad(
                inputs, padding=True, return_tensors="pt", max_length=MAX_LENGTH
            )
            inputs = {key: value.to(DEVICE) for key, value in inputs.items()}
            logits = self.model(**inputs, use_cache=False).logits[:, -1, :]
            true_vector = logits[:, self.true_id]
            false_vector = logits[:, self.false_id]
            # 用 yes/no 的 logit 差排序，而不是 sigmoid/softmax 概率：
            # 概率在强相关文档上会饱和到 1.0，导致多个候选并列，丢失排序信息。
            batch_scores = (true_vector - false_vector).float()
            scores.extend(batch_scores.cpu().tolist())
        return scores


class State:
    rerank: _Reranker | None = None


state = State()


@asynccontextmanager
async def lifespan(_: FastAPI):
    state.rerank = _Reranker(MODEL_PATH)
    yield
    state.rerank = None
    if DEVICE == "cuda":
        torch.cuda.empty_cache()


app = FastAPI(title="qwen3 reranker service", version="1", lifespan=lifespan)


class RerankRequest(BaseModel):
    query: str = Field(min_length=1)
    documents: list[str] = Field(min_length=1)
    top_n: int | None = None


class RerankItem(BaseModel):
    index: int
    score: float


class RerankResponse(BaseModel):
    results: list[RerankItem]
    model: str


@app.get("/health")
def health() -> dict[str, object]:
    info: dict[str, object] = {
        "status": "ok" if state.rerank else "loading",
        "device": DEVICE,
        "dtype": str(DTYPE).replace("torch.", ""),
        "model": os.path.basename(MODEL_PATH),
    }
    if DEVICE == "cuda":
        info["vram_reserved_mb"] = round(torch.cuda.memory_reserved() / 1024**2)
    return info


@app.post("/rerank", response_model=RerankResponse)
def rerank(req: RerankRequest) -> RerankResponse:
    if state.rerank is None:
        raise HTTPException(status_code=503, detail="Qwen3-Reranker 未加载")
    try:
        with _lock:
            scores = state.rerank.score(req.query, req.documents)
    except torch.cuda.OutOfMemoryError as exc:
        raise HTTPException(status_code=507, detail=f"显存不足: {exc}") from exc
    ranked = sorted(enumerate(scores), key=lambda pair: pair[1], reverse=True)
    if req.top_n:
        ranked = ranked[: req.top_n]
    return RerankResponse(
        results=[RerankItem(index=index, score=round(float(score), 6)) for index, score in ranked],
        model=os.path.basename(MODEL_PATH),
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        app,
        host=os.environ.get("QWEN3_RERANK_HOST", "127.0.0.1"),
        port=int(os.environ.get("QWEN3_RERANK_PORT", "8772")),
        log_level="info",
    )
