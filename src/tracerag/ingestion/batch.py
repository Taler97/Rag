"""旧项目 IR 批量入库。

输入是旧项目的 runs.jsonl + storage 目录：
  runs.jsonl 每行含 doc_id 与源 PDF 路径；
  storage/{doc_id}/v1/ir.json 是已经解析好的 DocumentIR。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from psycopg import Connection

from tracerag.ingestion.pipeline import IngestResult, ingest_ir
from tracerag.parsers.legacy_ir import load_ir
from tracerag.providers.embedding import Embedder


@dataclass
class BatchReport:
    ok: int = 0
    failed: int = 0
    skipped: int = 0
    chunks: int = 0
    errors: list[str] = field(default_factory=list)


def _read_runs(path: Path) -> list[dict]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def ingest_legacy(
    conn: Connection[dict],
    *,
    runs_path: Path,
    storage_root: Path,
    embedder: Embedder,
    limit: int | None = None,
    archive_root: Path | None = None,
) -> tuple[BatchReport, list[IngestResult]]:
    runs = _read_runs(runs_path)
    if limit:
        runs = runs[:limit]

    report = BatchReport()
    results: list[IngestResult] = []
    for run in runs:
        if run.get("status") != "ok":
            report.skipped += 1
            continue
        doc_id = str(run.get("doc_id") or "")
        ir_path = storage_root / doc_id / "v1" / "ir.json"
        if not doc_id or not ir_path.is_file():
            report.skipped += 1
            report.errors.append(f"{doc_id}: 缺少 IR {ir_path}")
            continue
        source_path = Path(str(run.get("path") or ""))
        try:
            ir = load_ir(ir_path)
            result = ingest_ir(
                conn,
                ir=ir,
                embedder=embedder,
                source_path=source_path if source_path.is_file() else None,
                storage_root=archive_root,
            )
            conn.commit()
        except Exception as exc:
            conn.rollback()
            report.failed += 1
            report.errors.append(f"{doc_id}: {type(exc).__name__}: {exc}")
            continue
        report.ok += 1
        report.chunks += result.chunk_count
        results.append(result)
        print(
            f"[ingest] {doc_id} pages={result.page_count} "
            f"chunks={result.chunk_count} parents={result.parent_count} "
            f"{result.elapsed_ms}ms"
        )
    return report, results


__all__ = ["BatchReport", "ingest_legacy"]
