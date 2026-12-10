"""ingest 子模块。"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

from tracerag.chunking import chunk_document
from tracerag.core.config import Settings
from tracerag.demosite.titles import backfill_titles
from tracerag.eval.gold_bootstrap import bootstrap as bootstrap_gold
from tracerag.eval.probes import compare_probe, load_probes, run_probes
from tracerag.ingestion.batch import ingest_legacy
from tracerag.ingestion.pipeline import file_content_hash, ingest_ir
from tracerag.ingestion.profile import dump_json as dump_profile_json
from tracerag.ingestion.profile import recommend as recommend_profile
from tracerag.ingestion.profile import render as render_profile
from tracerag.ingestion.profile import scan as scan_profile
from tracerag.ingestion.profile import summarize as summarize_profile
from tracerag.ingestion.rgb import ingest_rgb, load_rgb
from tracerag.ir.models import DocumentIR
from tracerag.ir.parser import SUPPORTED_SUFFIXES, ParseError, parse_file
from tracerag.parsers.legacy_ir import load_ir
from tracerag.providers.embedding import build_embedder
from tracerag.providers.llm import build_generator
from tracerag.providers.rerank import build_reranker
from tracerag.store.db import connect
from tracerag.store.documents import (
    get_active_index_version,
    get_active_spec,
    get_document,
    list_documents,
    restore_documents,
    set_active_spec,
    soft_delete_documents,
)
from tracerag.store.migrate import migrate

from ..common import (
    _assert_embedding_dim_or_exit,
    _chunker_config,
    _collect_ingest_inputs,
    _dsn,
    _dump,
    _ingest_doc_id,
    _settings,
)


def _cmd_profile(args: argparse.Namespace) -> int:
    """语料体检：采样统计格式/结构/语言，给出 parser 与切分建议；只读。"""
    settings = _settings(args)
    try:
        files, unsupported = _collect_ingest_inputs(
            args.paths, pattern=args.glob, limit=args.limit
        )
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if not files:
        print(f"没有找到可体检的文件（支持 {sorted(SUPPORTED_SUFFIXES)}）", file=sys.stderr)
        return 2
    if unsupported:
        detail = ", ".join(f"{ext}×{count}" for ext, count in sorted(unsupported.items()))
        print(
            f"跳过 {sum(unsupported.values())} 个不支持的文件（{detail}）",
            file=sys.stderr,
        )
    profile = scan_profile(files, sample_pages=args.sample_pages, deep=args.deep)
    summary = summarize_profile(profile, unsupported=unsupported)
    recommendation = recommend_profile(summary, current=_chunker_config(settings))
    print(render_profile(profile, summary, recommendation))
    if args.out:
        Path(args.out).write_text(
            dump_profile_json(profile, summary, recommendation), encoding="utf-8"
        )
        print(f"\nJSON 已写入 {args.out}")
    return 0

def _cmd_ingest_ir(args: argparse.Namespace) -> int:
    settings = _settings(args)
    dsn = _dsn(args, settings)
    migrate(dsn)
    embedder = build_embedder(settings)
    ir = load_ir(args.ir)
    source = Path(args.source) if args.source else None
    _assert_embedding_dim_or_exit(settings, dsn)
    conn = connect(dsn)
    try:
        result = ingest_ir(conn, ir=ir, embedder=embedder, source_path=source)
        if args.activate:
            set_active_spec(conn, embedder.spec.spec_id)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    print(_dump(asdict(result)))
    return 0

def _cmd_ingest(args: argparse.Namespace) -> int:
    """端到端入库：文件/目录 → 解析 → 切块 → 向量 → 探针 → 激活。"""
    settings = _settings(args)
    try:
        files, unsupported = _collect_ingest_inputs(
            args.paths, pattern=args.glob, limit=args.limit
        )
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if unsupported:
        detail = ", ".join(f"{ext}×{count}" for ext, count in sorted(unsupported.items()))
        print(
            f"跳过 {sum(unsupported.values())} 个不支持的文件（{detail}）；"
            f"当前支持 {sorted(SUPPORTED_SUFFIXES)}",
            file=sys.stderr,
        )
    if not files:
        print(
            f"没有找到可入库的文件（支持 {sorted(SUPPORTED_SUFFIXES)}）",
            file=sys.stderr,
        )
        return 2

    chunker_cfg = _chunker_config(settings)
    require = frozenset(
        part.strip() for part in (getattr(args, "require", "") or "").split(",") if part.strip()
    )
    parsed: list[tuple[Path, str, DocumentIR]] = []
    errors: list[dict[str, str]] = []
    for path in files:
        doc_id = _ingest_doc_id(path)
        try:
            ir = parse_file(
                path,
                doc_id=doc_id,
                parser=args.parser,
                require=require,
                ocr=args.ocr,
                ocr_provider=args.ocr_provider,
            )
        except ParseError as exc:
            errors.append({"path": str(path), "reason": exc.reason, "detail": exc.detail})
            if args.fail_fast:
                break
            continue
        parsed.append((path, doc_id, ir))

    if args.dry_run:
        preview = [
            {
                "path": str(path),
                "doc_id": doc_id,
                "pages": ir.page_count,
                "blocks": sum(len(page.blocks) for page in ir.pages),
                "chunks": len(chunk_document(ir, chunker_cfg)),
                "parser": ir.provenance.parser_id,
            }
            for path, doc_id, ir in parsed
        ]
        print(
            _dump(
                {
                    "dry_run": True,
                    "total": len(files),
                    "parsed": len(parsed),
                    "failed": len(errors),
                    "skipped_unsupported": unsupported,
                    "documents": preview,
                    "errors": errors,
                }
            )
        )
        return 1 if errors else 0

    dsn = _dsn(args, settings)
    migrate(dsn)
    embedder = build_embedder(settings)
    storage_root = Path(settings.storage.root) if args.archive else None

    _assert_embedding_dim_or_exit(settings, dsn)
    conn = connect(dsn)
    previous_spec = get_active_spec(conn)
    documents: list[dict[str, Any]] = []
    new_doc_ids: list[str] = []
    skipped = 0
    try:
        for path, doc_id, ir in parsed:
            content_hash = file_content_hash(path)
            existing = conn.execute(
                "SELECT content_hash FROM rag.documents WHERE doc_id = %s", (doc_id,)
            ).fetchone()
            unchanged = (
                existing is not None
                and not args.force
                and str(existing["content_hash"]) == content_hash
            )
            if unchanged:
                skipped += 1
                documents.append(
                    {
                        "path": str(path),
                        "doc_id": doc_id,
                        "status": "skipped",
                        "reason": "content_unchanged",
                    }
                )
                continue
            try:
                result = ingest_ir(
                    conn,
                    ir=ir,
                    embedder=embedder,
                    # 存绝对路径：reindex 可能从别的 cwd 调用，相对路径会失效
                    source_path=path.resolve(),
                    storage_root=storage_root,
                    chunker_cfg=chunker_cfg,
                )
                conn.commit()
            except Exception as exc:  # noqa: BLE001 - 单份失败不该拖垮整批
                conn.rollback()
                errors.append(
                    {"path": str(path), "reason": "ingest_failed", "detail": str(exc)}
                )
                if args.fail_fast:
                    break
                continue
            new_doc_ids.append(doc_id)
            documents.append(
                {
                    "path": str(path),
                    "doc_id": doc_id,
                    "status": "ingested",
                    **asdict(result),
                }
            )

        if args.activate and new_doc_ids:
            set_active_spec(conn, embedder.spec.spec_id)
            conn.commit()
        probe_report, blocked = _probe_guard(
            conn, settings, args, new_doc_ids, previous_spec
        )
        index_version = get_active_index_version(conn, embedder.spec.spec_id)
    finally:
        conn.close()

    print(
        _dump(
            {
                "dry_run": False,
                "total": len(files),
                "parsed": len(parsed),
                "ingested": len(new_doc_ids),
                "skipped": skipped,
                "skipped_unsupported": unsupported,
                "failed": len(errors),
                "documents": documents,
                "errors": errors,
                "probe": probe_report,
                "blocked": blocked,
                "index_version": index_version,
            }
        )
    )
    return 0 if not errors else 1

def _cmd_documents(args: argparse.Namespace) -> int:
    """文档列表 / 软删 / 恢复 / 单份重建。"""
    settings = _settings(args)
    dsn = _dsn(args, settings)
    command = args.documents_command

    if command == "reindex":
        return _reindex_document(args, settings, dsn)

    conn = connect(dsn)
    try:
        if command == "list":
            rows = list_documents(conn, limit=args.limit, include_deleted=args.all)
            print(_dump({"count": len(rows), "documents": rows}))
            return 0

        if command == "delete":
            deleted = soft_delete_documents(conn, args.doc_ids)
            conn.commit()
            missing = [doc_id for doc_id in args.doc_ids if doc_id not in deleted]
            print(_dump({"deleted": deleted, "not_found_or_already_deleted": missing}))
            return 0 if deleted else 1

        if command == "restore":
            restored = restore_documents(conn, args.doc_ids)
            conn.commit()
            missing = [doc_id for doc_id in args.doc_ids if doc_id not in restored]
            print(_dump({"restored": restored, "not_found_or_not_deleted": missing}))
            return 0 if restored else 1

        raise ValueError(f"未知的 documents 子命令: {command}")
    finally:
        conn.close()
    return 0

def _reindex_document(args: argparse.Namespace, settings: Settings, dsn: str) -> int:
    """用归档原件按当前配置重跑一份文档；找不到原件时明确报错，不猜路径。"""
    conn = connect(dsn)
    try:
        doc = get_document(conn, args.doc_id)
        if doc is None:
            print(f"文档不存在: {args.doc_id}", file=sys.stderr)
            return 2
        raw_path = str(doc.get("source_original_uri") or doc.get("source_uri") or "")
        path = Path(raw_path) if raw_path else None
        if path is None or not path.is_file():
            print(
                f"找不到原件（{raw_path or '未记录'}），无法重建。"
                "请用 `tracerag ingest <原文件> --force` 重新导入。",
                file=sys.stderr,
            )
            return 2

        ir = parse_file(path, doc_id=args.doc_id)
        embedder = build_embedder(settings)
        result = ingest_ir(
            conn,
            ir=ir,
            embedder=embedder,
            source_path=path,
            chunker_cfg=_chunker_config(settings),
        )
        conn.commit()
    finally:
        conn.close()
    print(_dump({"reindexed": asdict(result), "source": str(path)}))
    return 0

def _cmd_index_terms(args: argparse.Namespace) -> int:
    """为已有语料补建 BM25 词频索引（不重建 chunk，chunk_id 保持不变）。"""
    from tracerag.store.lexical import write_chunk_terms

    settings = _settings(args)
    dsn = _dsn(args, settings)
    conn = connect(dsn)
    try:
        rows = conn.execute(
            """
            SELECT chunk_id, doc_id, text
            FROM rag.chunks
            WHERE NOT is_parent
            ORDER BY chunk_id
            """
        ).fetchall()
        total = len(rows)
        batch = max(1, args.batch)
        for start in range(0, total, batch):
            window = rows[start : start + batch]
            write_chunk_terms(
                conn,
                chunks=[
                    (str(row["chunk_id"]), str(row["doc_id"]), str(row["text"]))
                    for row in window
                ],
            )
            conn.commit()
            print(f"  {min(start + batch, total)}/{total}", file=sys.stderr)
    finally:
        conn.close()

    # 不要回显 dsn：里面带口令
    print(_dump({"chunks": total}))
    return 0

def _cmd_gold(args: argparse.Namespace) -> int:
    """从语料冷启动候选金标（合成问题 + 检索回捞）。"""
    if args.gold_command != "bootstrap":
        raise ValueError(f"未知的 gold 子命令: {args.gold_command}")

    settings = _settings(args)
    dsn = _dsn(args, settings)
    try:
        generator = build_generator(settings)
    except RuntimeError as exc:
        print(f"出题需要 LLM：{exc}", file=sys.stderr)
        return 2

    embedder = build_embedder(settings)
    reranker = build_reranker(settings)
    conn = connect(dsn)
    try:
        candidates, model = bootstrap_gold(
            conn,
            settings=settings,
            embedder=embedder,
            generator=generator,
            reranker=reranker,
            per_doc=args.per_doc,
            limit=args.limit,
            top_k=args.top_k,
            min_chars=args.min_chars,
        )
    finally:
        conn.close()

    rows = [candidate.to_row(model) for candidate in candidates]
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8"
    )

    accepted = sum(1 for candidate in candidates if candidate.accepted)
    print(
        _dump(
            {
                "generated": len(candidates),
                "accepted": accepted,
                "hit_rate": round(accepted / len(candidates), 4) if candidates else 0.0,
                "out": str(out),
                "note": (
                    "合成问题：hit_rate 只说明这些 query 能捞回自己的出处，不代表语料质量；"
                    "确认后请把 synthetic 改为 false。"
                ),
            }
        )
    )
    return 0 if candidates else 1

def _probe_guard(
    conn: Any,
    settings: Settings,
    args: argparse.Namespace,
    new_doc_ids: list[str],
    previous_spec: str | None,
) -> tuple[dict[str, Any] | None, bool]:
    if not getattr(args, "probe_queries", None):
        return None, False
    cases = load_probes(args.probe_queries)
    report = run_probes(conn, cases, settings, top_k=args.probe_top_k)
    blocked = False
    if args.probe_baseline:
        baseline = json.loads(Path(args.probe_baseline).read_text(encoding="utf-8"))
        report["compare"] = compare_probe(baseline, report)
        compare = report["compare"]
        blocked = isinstance(compare, dict) and bool(compare.get("degraded"))
    if blocked and args.block_on_degraded:
        if new_doc_ids:
            conn.execute(
                "DELETE FROM rag.documents WHERE doc_id = ANY(%s)", (new_doc_ids,)
            )
        if previous_spec:
            set_active_spec(conn, previous_spec)
        conn.commit()
        report["rolled_back"] = True
    return report, blocked and args.block_on_degraded

def _cmd_ingest_legacy(args: argparse.Namespace) -> int:
    settings = _settings(args)
    dsn = _dsn(args, settings)
    migrate(dsn)
    embedder = build_embedder(settings)
    conn = connect(dsn)
    previous_spec = get_active_spec(conn)
    before_docs = {
        str(row["doc_id"])
        for row in conn.execute("SELECT doc_id FROM rag.documents").fetchall()
    }
    try:
        report, results = ingest_legacy(
            conn,
            runs_path=Path(args.runs),
            storage_root=Path(args.storage),
            embedder=embedder,
            limit=args.limit,
            archive_root=Path(args.archive) if args.archive else None,
        )
        if args.activate and report.ok:
            set_active_spec(conn, embedder.spec.spec_id)
            conn.commit()
        new_ids = [item.doc_id for item in results if item.doc_id not in before_docs]
        probe_report, blocked = _probe_guard(
            conn, settings, args, new_ids, previous_spec
        )
    finally:
        conn.close()
    print(
        _dump(
            {
                "ok": report.ok,
                "failed": report.failed,
                "skipped": report.skipped,
                "chunks": report.chunks,
                "errors": report.errors,
                "documents": [result.doc_id for result in results],
            }
        )
    )
    if probe_report is not None:
        print(_dump({"probe": probe_report}))
    return 0 if report.failed == 0 and not blocked else 1

def _cmd_retitle(args: argparse.Namespace) -> int:
    settings = _settings(args)
    dsn = _dsn(args, settings)
    migrate(dsn)
    conn = connect(dsn)
    try:
        results = backfill_titles(conn, dry_run=bool(args.dry_run))
    finally:
        conn.close()
    print(_dump({"count": len(results), "dry_run": bool(args.dry_run), "items": results}))
    return 0

def _cmd_ingest_rgb(args: argparse.Namespace) -> int:
    settings = _settings(args)
    dsn = _dsn(args, settings)
    migrate(dsn)
    embedder = build_embedder(settings)
    records = load_rgb(args.path)
    if args.limit:
        records = records[: args.limit]
    conn = connect(dsn)
    previous_spec = get_active_spec(conn)
    before_docs = {
        str(row["doc_id"])
        for row in conn.execute("SELECT doc_id FROM rag.documents").fetchall()
    }
    try:
        results = ingest_rgb(
            conn,
            records=records,
            embedder=embedder,
            activate=args.activate,
        )
        new_ids = [item.doc_id for item in results if item.doc_id not in before_docs]
        probe_report, blocked = _probe_guard(
            conn, settings, args, new_ids, previous_spec
        )
    finally:
        conn.close()
    print(
        _dump(
            {
                "documents": len(results),
                "chunks": sum(item.chunks for item in results),
                "gold_chunks": sum(item.gold_chunks for item in results),
                "activate": args.activate,
            }
        )
    )
    if probe_report is not None:
        print(_dump({"probe": probe_report}))
    return 1 if blocked else 0
