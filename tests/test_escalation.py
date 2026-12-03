from __future__ import annotations

from tracerag.core.config import Settings
from tracerag.eval.escalation import recommend_campaigns


def test_recall_at_limit_escalates_to_chunk_parser() -> None:
    failures = [
        {"stage": "retrieval", "subtype": "gold_not_recalled"}
        for _ in range(5)
    ]
    settings = Settings(retrieval={"recall_k": 150, "ef_search": 256})
    campaigns = recommend_campaigns(failures, settings)
    assert campaigns and campaigns[0].kind == "chunk/parser"


def test_generation_failures_escalate_to_prompt() -> None:
    failures = [
        {"stage": "generation", "subtype": "gold_context_failed"}
        for _ in range(5)
    ]
    campaigns = recommend_campaigns(failures, Settings())
    assert any(item.kind == "generation" for item in campaigns)
