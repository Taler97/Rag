from __future__ import annotations

import pytest

from tracerag.core.config import Settings
from tracerag.providers.rerank import build_reranker
from tracerag.providers.rerank.cascade import CascadeReranker


class FakeReranker:
    def __init__(self, model_id: str, ranked: list[tuple[int, float]]) -> None:
        self.model_id = model_id
        self._ranked = ranked
        self.seen: list[str] = []
        self.top_n: int | None = None

    def rerank(
        self,
        query: str,
        documents: list[str],
        top_n: int | None = None,
    ) -> list[tuple[int, float]]:
        self.seen = list(documents)
        self.top_n = top_n
        ranked = self._ranked[: len(documents)]
        return ranked[:top_n] if top_n else ranked


def test_cascade_filters_then_remaps_original_indices() -> None:
    coarse = FakeReranker("local-06", [(2, 0.9), (0, 0.8), (1, 0.7)])
    fine = FakeReranker("cloud-8b", [(1, 0.99), (0, 0.1)])
    cascade = CascadeReranker(coarse, fine, coarse_keep=2)

    result = cascade.rerank("q", ["d0", "d1", "d2"], top_n=1)

    assert coarse.seen == ["d0", "d1", "d2"]
    assert coarse.top_n == 2
    assert fine.seen == ["d2", "d0"]
    assert result == [(0, 0.99)]


def test_cascade_empty_inputs_and_empty_coarse_result() -> None:
    cascade = CascadeReranker(
        FakeReranker("coarse", []),
        FakeReranker("fine", []),
        coarse_keep=3,
    )
    assert cascade.rerank("q", []) == []
    assert cascade.rerank("q", ["d0"]) == []


def test_cascade_rejects_fine_out_of_range() -> None:
    cascade = CascadeReranker(
        FakeReranker("coarse", [(0, 0.9)]),
        FakeReranker("fine", [(3, 0.9)]),
        coarse_keep=2,
    )
    with pytest.raises(ValueError, match="越界"):
        cascade.rerank("q", ["d0"])


def test_cascade_dedupes_coarse_indices() -> None:
    coarse = FakeReranker("coarse", [(0, 0.9), (1, 0.7), (0, 0.8)])
    fine = FakeReranker("fine", [(0, 0.5), (1, 0.6)])
    cascade = CascadeReranker(coarse, fine, coarse_keep=3)
    assert cascade.rerank("q", ["d0", "d1"]) == [(1, 0.6), (0, 0.5)]


def test_factory_builds_cascade(monkeypatch) -> None:
    monkeypatch.setenv("SILICONFLOW_API_KEY", "k")
    settings = Settings(
        models={
            "rerank": {
                "provider": "cascade",
                "coarse_keep": 30,
                "coarse": {
                    "provider": "local",
                    "base_url": "http://127.0.0.1:8772",
                    "model": "Qwen/Qwen3-Reranker-0.6B",
                },
                "fine": {
                    "provider": "siliconflow",
                    "api_base_url": "https://api.siliconflow.cn/v1",
                    "model": "Qwen/Qwen3-Reranker-8B",
                },
            }
        }
    )
    reranker = build_reranker(settings)
    assert isinstance(reranker, CascadeReranker)
    assert reranker.coarse_keep == 30
    assert "Qwen/Qwen3-Reranker-0.6B" in reranker.model_id
    assert "Qwen/Qwen3-Reranker-8B" in reranker.model_id


def test_factory_rejects_incomplete_cascade() -> None:
    settings = Settings(models={"rerank": {"provider": "cascade"}})
    with pytest.raises(ValueError, match="coarse 和 fine"):
        build_reranker(settings)
