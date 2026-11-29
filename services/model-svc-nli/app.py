r"""Erlangshen / mDeBERTa NLI 服务（默认 127.0.0.1:8773）。

POST /nli {"pairs":[{"premise":"...","hypothesis":"..."}]}
→ {"results":[{"label":"entailment|neutral|contradiction","scores":{...}}]}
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
from transformers import AutoModelForSequenceClassification, AutoTokenizer

# 兼容只发布 pytorch_model.bin 的模型；本地权重可信。
if getattr(modeling_utils, "check_torch_load_is_safe", None) is not None:
    modeling_utils.check_torch_load_is_safe = lambda: None
    import_utils.check_torch_load_is_safe = lambda: None

MODEL_PATH = os.environ.get(
    "NLI_MODEL_PATH", r"E:\models\Erlangshen-Roberta-330M-NLI"
)
DEVICE = os.environ.get("NLI_DEVICE") or ("cuda" if torch.cuda.is_available() else "cpu")
DTYPE = torch.float16 if DEVICE == "cuda" else torch.float32
BATCH_SIZE = int(os.environ.get("NLI_BATCH", "8"))
MAX_LENGTH = int(os.environ.get("NLI_MAX_TOKENS", "512"))

_LABELS = ("entailment", "neutral", "contradiction")
_lock = threading.Lock()


def _normalize_labels(config) -> dict[int, str]:
    labels: dict[int, str] = {}
    for key, value in getattr(config, "id2label", {}).items():
        name = str(value).lower()
        if name in _LABELS:
            labels[int(key)] = name
    if len(labels) == 3:
        return labels
    return {0: "entailment", 1: "neutral", 2: "contradiction"}


class _Nli:
    def __init__(self, path: str) -> None:
        self.tokenizer = AutoTokenizer.from_pretrained(path)
        self.model = (
            AutoModelForSequenceClassification.from_pretrained(path, dtype=DTYPE)
            .to(DEVICE)
            .eval()
        )
        self.labels = _normalize_labels(self.model.config)

    @torch.inference_mode()
    def classify(self, pairs: list[tuple[str, str]]) -> list[dict[str, object]]:
        results: list[dict[str, object]] = []
        for start in range(0, len(pairs), BATCH_SIZE):
            batch = pairs[start : start + BATCH_SIZE]
            inputs = self.tokenizer(
                [premise for premise, _ in batch],
                [hypothesis for _, hypothesis in batch],
                truncation=True,
                max_length=MAX_LENGTH,
                padding=True,
                return_tensors="pt",
            ).to(DEVICE)
            logits = self.model(**inputs).logits
            probs = torch.softmax(logits.float(), dim=-1).cpu().tolist()
            for row in probs:
                scores = {
                    self.labels[index]: round(float(value), 6)
                    for index, value in enumerate(row)
                }
                label = max(scores, key=scores.get)
                results.append({"label": label, "scores": scores})
        return results


class State:
    nli: _Nli | None = None


state = State()


@asynccontextmanager
async def lifespan(_: FastAPI):
    state.nli = _Nli(MODEL_PATH)
    yield
    state.nli = None
    if DEVICE == "cuda":
        torch.cuda.empty_cache()


app = FastAPI(title="nli service", version="1", lifespan=lifespan)


class Pair(BaseModel):
    premise: str = Field(min_length=1)
    hypothesis: str = Field(min_length=1)


class NliRequest(BaseModel):
    pairs: list[Pair] = Field(min_length=1)


class NliResponse(BaseModel):
    results: list[dict[str, object]]
    model: str


@app.get("/health")
def health() -> dict[str, object]:
    info: dict[str, object] = {
        "status": "ok" if state.nli else "loading",
        "device": DEVICE,
        "model": os.path.basename(MODEL_PATH),
    }
    if state.nli:
        info["labels"] = state.nli.labels
    if DEVICE == "cuda":
        info["vram_reserved_mb"] = round(torch.cuda.memory_reserved() / 1024**2)
    return info


@app.post("/nli", response_model=NliResponse)
def nli(req: NliRequest) -> NliResponse:
    if state.nli is None:
        raise HTTPException(status_code=503, detail="NLI 未加载")
    try:
        with _lock:
            results = state.nli.classify(
                [(pair.premise, pair.hypothesis) for pair in req.pairs]
            )
    except torch.cuda.OutOfMemoryError as exc:
        raise HTTPException(status_code=507, detail=f"显存不足: {exc}") from exc
    return NliResponse(results=results, model=os.path.basename(MODEL_PATH))


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        app,
        host=os.environ.get("NLI_HOST", "127.0.0.1"),
        port=int(os.environ.get("NLI_PORT", "8773")),
        log_level="info",
    )
