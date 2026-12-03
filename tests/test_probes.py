from __future__ import annotations

import json
from pathlib import Path

from tracerag.eval.probes import compare_probe, load_probes


def test_load_probes_and_compare(tmp_path: Path) -> None:
    path = tmp_path / "probes.jsonl"
    path.write_text(
        json.dumps({"query": "q", "gold_chunk_ids": ["c1"]}, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    cases = load_probes(path)
    assert cases[0].gold_chunk_ids == ["c1"]
    same = compare_probe({"hit@1": 0.8, "p95_ms": 100}, {"hit@1": 0.8, "p95_ms": 100})
    assert same["degraded"] is False
    degraded = compare_probe({"hit@1": 0.8, "p95_ms": 100}, {"hit@1": 0.6, "p95_ms": 200})
    assert degraded["degraded"] is True
