"""评测数据集加载。"""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, Field


class EvalQuery(BaseModel):
    id: str
    query: str
    level: str = "l1"
    language: str | None = None
    answerability: str | None = None
    split: str = "dev"


class Qrel(BaseModel):
    query_id: str
    doc_content_hash: str
    page: int = 0
    char_start: int = 0
    char_end: int = 0
    grade: int = Field(default=1, ge=0)


def _read_json(path: Path):
    if path.suffix.lower() == ".jsonl":
        return [
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        return data.get("items") or data.get("queries") or data.get("qrels") or []
    return data


def load_queries(path: str | Path) -> list[EvalQuery]:
    return [EvalQuery.model_validate(item) for item in _read_json(Path(path))]


def load_qrels(path: str | Path) -> list[Qrel]:
    return [Qrel.model_validate(item) for item in _read_json(Path(path))]


def group_qrels(qrels: list[Qrel]) -> dict[str, set[str]]:
    grouped: dict[str, set[str]] = {}
    for qrel in qrels:
        if qrel.grade > 0:
            grouped.setdefault(qrel.query_id, set()).add(qrel.doc_content_hash)
    return grouped


__all__ = ["EvalQuery", "Qrel", "group_qrels", "load_qrels", "load_queries"]
