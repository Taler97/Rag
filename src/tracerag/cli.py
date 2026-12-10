"""M0 命令行：配置、迁移、trace、任务、评测骨架。"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import asdict
from datetime import date
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _package_version
from itertools import combinations, product
from pathlib import Path
from time import perf_counter, sleep
from typing import Any

from tracerag.analysis.consistency import find_conflicts, is_conflict, pair_relation
from tracerag.analysis.nli import find_hybrid_conflicts, find_nli_conflicts, hybrid_pair
from tracerag.answer import (
    REJECT_MESSAGE,
    GatePolicy,
    assemble,
    check_answer_support,
    check_citations,
    generate_answer,
    judge_answerability,
    resolve_conflicts,
)
from tracerag.chunking import ChunkerConfig, chunk_document
from tracerag.core.config import Settings, load_settings
from tracerag.core.contracts import Citation
from tracerag.demosite.titles import backfill_titles
from tracerag.eval.attribution import attribute_trace
from tracerag.eval.attribution_deep import attribute_trace_deep
from tracerag.eval.compare import run as run_report_compare
from tracerag.eval.counterfactual import evaluate_conflict, evaluate_counterfactual
from tracerag.eval.dashboard import collect_dashboard, render_dashboard
from tracerag.eval.datasets import load_qrels, load_queries
from tracerag.eval.escalation import recommend_campaigns
from tracerag.eval.experiments import canary_start_decision, create_experiment
from tracerag.eval.gold_bootstrap import bootstrap as bootstrap_gold
from tracerag.eval.judge import judge_answer_correct
from tracerag.eval.l2 import load_items as load_l2_items
from tracerag.eval.l2 import replay as replay_l2
from tracerag.eval.l2 import summarize as summarize_l2
from tracerag.eval.locator import resolve_qrels
from tracerag.eval.metrics import hit_at_k, mean, reciprocal_rank
from tracerag.eval.probes import compare_probe, load_probes, run_probes
from tracerag.eval.registry import (
    activate_config,
    create_config_version,
    get_param,
    list_config_versions,
    seed_params,
    validate_param_change,
)
from tracerag.eval.reporting import (
    SCHEMA,
    all_requested_metrics,
    bootstrap_ci,
    metrics_with_ci,
    now_iso,
    sample_fingerprint,
)
from tracerag.eval.rgb import answer_matches
from tracerag.eval.sampler import daily_summary, sample_traces
from tracerag.eval.shadow import compare_trace, summarize
from tracerag.eval.worker import controller_tick
from tracerag.eval.worker import tick as run_canary_tick
from tracerag.ingestion.batch import ingest_legacy
from tracerag.ingestion.pipeline import file_content_hash, ingest_ir
from tracerag.ingestion.profile import dump_json as dump_profile_json
from tracerag.ingestion.profile import recommend as recommend_profile
from tracerag.ingestion.profile import render as render_profile
from tracerag.ingestion.profile import scan as scan_profile
from tracerag.ingestion.profile import summarize as summarize_profile
from tracerag.ingestion.rgb import ingest_rgb, load_rgb, record_chunks
from tracerag.ir.models import DocumentIR
from tracerag.ir.parser import SUPPORTED_SUFFIXES, ParseError, parse_file
from tracerag.onboarding.answers import Answers, InitError, collect_interactive, load_answers
from tracerag.onboarding.check import has_failure, run_checks
from tracerag.onboarding.check import render as render_health
from tracerag.onboarding.check import to_dict as checks_to_dict
from tracerag.onboarding.probe import align_dimension, apply_migrations, probe_embedding
from tracerag.onboarding.render import host_dsn, mask, render_all, write_all
from tracerag.parsers.legacy_ir import load_ir
from tracerag.providers.embedding import build_embedder
from tracerag.providers.llm import build_generator
from tracerag.providers.nli import build_nli
from tracerag.providers.rerank import build_reranker
from tracerag.retrieval import retrieve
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
from tracerag.store.failures import write_failure_case
from tracerag.store.jobs import PgJobQueue
from tracerag.store.migrate import MigrationError, migrate
from tracerag.store.schema import EmbeddingDimError, assert_embedding_dim, set_embedding_dim
from tracerag.store.traces import get_trace, list_traces


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, default=str)


def _cli_version() -> str:
    try:
        return _package_version("tracerag")
    except PackageNotFoundError:  # 直接跑源码树、未安装成 distribution 时
        return "0.0.0+unknown"


def _mask_dsn(dsn: str) -> str:
    return re.sub(r"(://[^:/@]+:)[^@]+(@)", r"\1***\2", dsn)


def _settings(args: argparse.Namespace) -> Settings:
    return load_settings(getattr(args, "config", None))


def _dsn(args: argparse.Namespace, settings: Settings) -> str:
    return getattr(args, "dsn", None) or settings.database.dsn


def _chunker_config(settings: Settings) -> ChunkerConfig:
    """把 ``settings.chunking`` 转成切分器配置；默认值与历史行为一致。"""
    return ChunkerConfig(**settings.chunking.model_dump())


def _cmd_config_show(args: argparse.Namespace) -> int:
    settings = _settings(args)
    data = settings.model_dump(mode="json")
    data["database"]["dsn"] = _mask_dsn(data["database"]["dsn"])
    print(_dump(data))
    return 0


def _cmd_init(args: argparse.Namespace) -> int:
    """生成配置并校验环境：写文件 → 迁移 → 探测模型 → 对齐维度。"""
    root = Path(args.dir)
    try:
        if args.answers:
            answers = load_answers(Path(args.answers))
        elif args.yes:
            answers = Answers().resolve()
        else:
            answers = collect_interactive()
        files = render_all(answers, root=root)
    except InitError as exc:
        print(f"初始化失败：{exc}", file=sys.stderr)
        return 2

    if args.dry_run:
        for item in files:
            print(f"--- {item.path} ---")
            print(mask(item.content))
        print("dry-run：未写入任何文件")
        return 0

    try:
        for line in write_all(files, force=args.force):
            print(line)
    except FileExistsError as exc:
        print(f"未写入：{exc}", file=sys.stderr)
        return 1

    dsn = args.dsn or host_dsn(answers)
    try:
        applied = apply_migrations(dsn)
    except Exception as exc:  # noqa: BLE001
        print(f"迁移失败：{exc}", file=sys.stderr)
        return 1
    print("迁移：" + (f"已应用 {len(applied)} 个" if applied else "无待应用"))

    probe = probe_embedding(answers)
    print(("[ok] " if probe.ok else "[fail] ") + "模型探测：" + probe.detail)
    if not probe.ok:
        return 1

    ok, detail = align_dimension(dsn, answers.embedding_dim, fix=args.fix_dim)
    print(("[ok] " if ok else "[fail] ") + "维度对齐：" + detail)
    if not ok:
        return 1

    if answers.corpus:
        print(f"下一步：tracerag profile {answers.corpus}")
        print(f"        tracerag ingest {answers.corpus} --activate")
    else:
        print("下一步：tracerag profile <语料目录>，再 ingest --activate")
    return 0


def _cmd_migrate(args: argparse.Namespace) -> int:
    settings = _settings(args)
    dsn = _dsn(args, settings)
    migrations_dir = Path(args.dir) if args.dir else None
    try:
        applied = migrate(dsn, migrations_dir=migrations_dir, dry_run=args.dry_run)
    except MigrationError as exc:
        # 并发冲突或历史文件被改：给出可操作的说明，而不是抛栈
        print(f"迁移被拒绝：{exc}", file=sys.stderr)
        return 1
    if not applied:
        print("没有待应用的迁移")
    else:
        prefix = "待应用" if args.dry_run else "已应用"
        print(f"{prefix} {len(applied)} 个迁移：")
        for version in applied:
            print(f"  - {version}")
    return 0


def _cmd_db_set_embedding_dim(args: argparse.Namespace) -> int:
    """把向量列改成指定维度并重建 HNSW；安装期执行，一个库一个维度。"""
    settings = _settings(args)
    configured = settings.models.embedding.dim
    if not args.force and configured != args.dim:
        print(
            f"配置 models.embedding.dim={configured}，命令 --dim={args.dim}；"
            "两边不一致会建出一个用不上的库。确需强制请加 --force。",
            file=sys.stderr,
        )
        return 2
    with connect(_dsn(args, settings)) as conn:
        try:
            change = set_embedding_dim(
                conn,
                args.dim,
                drop_embeddings=args.drop_embeddings,
                dry_run=args.dry_run,
                hnsw_m=settings.retrieval.hnsw_m,
                hnsw_ef_construction=settings.retrieval.hnsw_ef_construction,
            )
        except EmbeddingDimError as exc:
            print(f"维度未变更：{exc}", file=sys.stderr)
            return 1
        conn.commit()
    for line in change.actions:
        print(line)
    if change.changed and not args.dry_run:
        print("下一步：tracerag ingest <语料路径> --activate（按新维度重建向量）")
    return 0


def _assert_embedding_dim_or_exit(settings: Settings, dsn: str) -> None:
    """入库前核对列维度；不一致立刻退出，避免写到一半才由数据库报错。"""
    probe = connect(dsn)
    try:
        assert_embedding_dim(probe, settings.models.embedding.dim)
    except EmbeddingDimError as exc:
        print(f"向量维度不匹配：{exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    finally:
        probe.close()


def _cmd_trace_get(args: argparse.Namespace) -> int:
    settings = _settings(args)
    with connect(_dsn(args, settings)) as conn:
        trace = get_trace(conn, args.request_id)
    if trace is None:
        print(f"未找到 trace: {args.request_id}", file=sys.stderr)
        return 1
    print(trace.model_dump_json(indent=2))
    return 0


def _cmd_jobs(args: argparse.Namespace) -> int:
    settings = _settings(args)
    with connect(_dsn(args, settings)) as conn:
        queue = PgJobQueue(conn)
        if args.jobs_command == "stats":
            print(_dump(queue.stats()))
            return 0
        try:
            payload = json.loads(args.payload)
        except json.JSONDecodeError as exc:
            print(f"payload 不是合法 JSON: {exc}", file=sys.stderr)
            return 2
        job_id = queue.enqueue(args.kind, payload, max_attempts=args.max_attempts)
        conn.commit()
    print(f"job_id={job_id}")
    return 0


def _cmd_eval(args: argparse.Namespace) -> int:
    queries = load_queries(args.dataset)
    qrels = load_qrels(args.qrels) if args.qrels else []
    languages: dict[str, int] = {}
    for query in queries:
        key = query.language or "unknown"
        languages[key] = languages.get(key, 0) + 1

    summary = {
        "dataset": str(Path(args.dataset)),
        "queries": len(queries),
        "qrels": len(qrels),
        "languages": languages,
        "note": "M0 只加载数据与校验格式；M1 接入检索后跑 hit@k / recall@k / nDCG / MRR。",
    }
    print(_dump(summary))
    if not args.dry_run:
        print("M0 暂不支持真实检索评测，请使用 --dry-run。", file=sys.stderr)
        return 1
    return 0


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


def _collect_ingest_inputs(
    paths: list[str], *, pattern: str | None, limit: int | None
) -> tuple[list[Path], dict[str, int]]:
    """展开目录、按扩展名过滤、去重；保持稳定的输入顺序。

    返回 ``(可入库文件, 被跳过的扩展名计数)``。跳过计数是给用户看的：
    目录里混着 ``.doc``/``.html`` 时，静默丢弃会让人以为全都入库了。
    """
    supported = SUPPORTED_SUFFIXES
    found: list[Path] = []
    missing: list[str] = []
    skipped: dict[str, int] = {}
    for raw in paths:
        path = Path(raw)
        if path.is_dir():
            found.extend(
                item for item in sorted(path.rglob(pattern or "*")) if item.is_file()
            )
        elif path.is_file():
            found.append(path)
        else:
            missing.append(raw)
    if missing:
        raise FileNotFoundError("路径不存在: " + ", ".join(missing))

    unique: list[Path] = []
    seen: set[Path] = set()
    for item in found:
        if item.suffix.lower() not in supported:
            key = item.suffix.lower() or "(无扩展名)"
            skipped[key] = skipped.get(key, 0) + 1
            continue
        resolved = item.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        unique.append(item)
    return (unique[:limit] if limit else unique), skipped


def _ingest_doc_id(path: Path) -> str:
    """doc_id 由相对路径决定：同一份文件重复入库走替换，换路径视为新文档。"""
    resolved = path.resolve()
    try:
        key = resolved.relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        key = resolved.as_posix()
    return "doc_" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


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


def _cmd_regress(args: argparse.Namespace) -> int:
    """跑回答质量回归夹具；任一用例失败则退出码 1。"""
    from tracerag.eval.regress import load_cases, run_case

    settings = _settings(args)
    dsn = _dsn(args, settings)
    cases = load_cases(Path(args.cases))
    if args.only:
        wanted = {item.strip() for item in args.only.split(",") if item.strip()}
        cases = [case for case in cases if case.klass in wanted]
    if not cases:
        print("没有可跑的用例", file=sys.stderr)
        return 2

    embedder = build_embedder(settings)
    reranker = build_reranker(settings)
    generator = None
    if any(case.klass != "truncation" for case in cases):
        try:
            generator = build_generator(settings)
        except RuntimeError as exc:
            print(f"判定类用例需要 LLM：{exc}", file=sys.stderr)
            return 2

    conn = connect(dsn)
    try:
        results = [
            run_case(
                conn,
                settings=settings,
                embedder=embedder,
                reranker=reranker,
                generator=generator,
                case=case,
            )
            for case in cases
        ]
    finally:
        conn.close()

    failed = [item for item in results if not item.ok]
    print(
        _dump(
            {
                "total": len(results),
                "passed": len(results) - len(failed),
                "failed": len(failed),
                "cases": [
                    {
                        "id": item.case_id,
                        "class": item.klass,
                        "ok": item.ok,
                        "verdict": item.verdict,
                        "reasons": item.reasons,
                    }
                    for item in results
                ],
            }
        )
    )
    return 1 if failed else 0


def _cmd_source(args: argparse.Namespace) -> int:
    """把一条引用还原成原文：章节 / 页码 / 字符区间 + 上下文。"""
    from tracerag.store.documents import get_chunk_source

    settings = _settings(args)
    dsn = _dsn(args, settings)
    conn = connect(dsn)
    try:
        payload = get_chunk_source(conn, args.chunk_id, context=args.context)
    finally:
        conn.close()
    if payload is None:
        print(f"找不到 chunk: {args.chunk_id}", file=sys.stderr)
        return 1
    print(_dump(payload))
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


def _cmd_search(args: argparse.Namespace) -> int:
    settings = _settings(args)
    dsn = _dsn(args, settings)
    embedder = build_embedder(settings)
    reranker = None if args.no_rerank else build_reranker(settings)
    conn = connect(dsn)
    try:
        result = retrieve(
            conn,
            query=args.query,
            embedder=embedder,
            reranker=reranker,
            settings=settings,
            top_k=args.top_k,
            recall_k=args.recall_k,
            rerank_top_n=args.rerank_top_n,
        )
        evidence = result.evidence
        latency = result.latency_ms
    finally:
        conn.close()
    if args.json:
        payload = {
            "latency_ms": latency,
            "evidence": [item.model_dump(mode="json") for item in evidence],
        }
        print(_dump(payload))
        return 0
    print(f"latency_ms={latency}")
    for index, item in enumerate(evidence, start=1):
        score = item.rerank_score if item.rerank_score is not None else item.vec_score or 0.0
        section = " > ".join(item.section_path) or "(无章节)"
        print(
            f"{index}. score={score:.4f} {item.chunk_id} "
            f"p{item.page_from}-{item.page_to} {section}"
        )
        print(f"   {item.text[:160].replace(chr(10), ' ')}")
    return 0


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


def _l1_group_keys(row: dict[str, Any]) -> list[str]:
    keys = ["all"]
    if row.get("qtype"):
        keys.append(f"qtype={row['qtype']}")
    if row.get("kind"):
        keys.append(f"kind={row['kind']}")
    return keys


def _cmd_eval_l1(args: argparse.Namespace) -> int:
    settings = _settings(args)
    dsn = _dsn(args, settings)
    embedder = build_embedder(settings)
    reranker = None if args.no_rerank else build_reranker(settings)
    queries = [
        json.loads(line)
        for line in Path(args.queries).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if args.limit:
        queries = queries[: args.limit]

    qrels = load_qrels(args.qrels) if getattr(args, "qrels", None) else []
    groups: dict[str, dict[str, list[float]]] = {}
    records: list[dict[str, Any]] = []
    unresolved_records: list[dict[str, Any]] = []
    unresolved_counts: dict[str, int] = {}
    unresolved = 0
    index_version = "unknown"
    conn = connect(dsn)
    try:
        active_spec = get_active_spec(conn) or embedder.spec.spec_id
        index_version = get_active_index_version(conn, active_spec)
        resolutions = resolve_qrels(conn, qrels) if qrels else {}
        for row in queries:
            qid = str(row.get("qid") or row.get("id") or "")
            keys = _l1_group_keys(row)
            if qrels:
                resolution = resolutions.get(qid)
                relevant = resolution.chunk_ids if resolution else set()
                if not relevant:
                    unresolved += 1
                    for key in keys:
                        unresolved_counts[key] = unresolved_counts.get(key, 0) + 1
                    unresolved_records.append(
                        {
                            "qid": qid,
                            "query": row["query"],
                            "reason": resolution.reason if resolution else "unresolved",
                        }
                    )
                    continue
                gold: str | None = None
            else:
                gold = str(row["chunk_id"])
                relevant = {gold}
            result = retrieve(
                conn,
                query=str(row["query"]),
                embedder=embedder,
                reranker=reranker,
                settings=settings,
                top_k=args.top_k,
                recall_k=args.recall_k,
                rerank_top_n=args.rerank_top_n,
            )
            evidence = result.evidence
            ranked = [item.chunk_id for item in evidence]
            hit_ranks = [ranked.index(chunk_id) + 1 for chunk_id in relevant if chunk_id in ranked]
            rank = min(hit_ranks) if hit_ranks else None
            values = {
                "hit@1": hit_at_k(ranked, relevant, 1),
                "hit@5": hit_at_k(ranked, relevant, 5),
                "hit@10": hit_at_k(ranked, relevant, 10),
                "mrr": reciprocal_rank(ranked, relevant),
            }
            for key in keys:
                bucket = groups.setdefault(
                    key, {"hit@1": [], "hit@5": [], "hit@10": [], "mrr": []}
                )
                for name, value in values.items():
                    bucket[name].append(value)
            records.append(
                {
                    "qid": qid,
                    "query": row["query"],
                    "gold": gold,
                    "gold_chunks": sorted(relevant),
                    "rank": rank,
                    **values,
                }
            )
    finally:
        conn.close()

    metrics = {key: metrics_with_ci(bucket) for key, bucket in groups.items()}
    unresolved_rate = round(unresolved / len(queries), 4) if queries else 0.0
    coverage = {
        "n_requested": len(queries),
        "n_scored": len(records),
        "unresolved": unresolved,
        "unresolved_rate": unresolved_rate,
        "all_requested": all_requested_metrics(groups, unresolved_counts),
    }
    output = {
        "schema": SCHEMA,
        "level": "l1",
        "created_at": now_iso(),
        "config": {
            "queries": len(queries),
            "sample_sha1": sample_fingerprint(
                str(row.get("qid") or row.get("id") or "") for row in queries
            ),
            "top_k": args.top_k,
            "recall_k": args.recall_k,
            "rerank_top_n": args.rerank_top_n,
            "rerank": reranker is not None,
            "embedding": embedder.spec.spec_id,
            "index_version": index_version,
            "qrels": str(args.qrels) if getattr(args, "qrels", None) else None,
            "unresolved_queries": unresolved,
        },
        "groups": metrics,
        "coverage": coverage,
        "records": records,
        "unresolved": unresolved_records,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(_dump(output), encoding="utf-8")
    print(_dump(metrics))
    if unresolved:
        print(
            f"warning: {unresolved}/{len(queries)} queries unresolved "
            f"({unresolved_rate:.1%}); see coverage.all_requested",
            file=sys.stderr,
        )
    print(f"report: {out}")
    max_unresolved = getattr(args, "max_unresolved_rate", None)
    if max_unresolved is not None and unresolved_rate > max_unresolved:
        print(
            f"unresolved_rate {unresolved_rate:.2%} > {max_unresolved:.2%}",
            file=sys.stderr,
        )
        return 1
    return 0


def _cmd_activate_spec(args: argparse.Namespace) -> int:
    settings = _settings(args)
    dsn = _dsn(args, settings)
    with connect(dsn) as conn:
        set_active_spec(conn, args.spec_id)
        conn.commit()
    print(f"active_spec={args.spec_id}")
    return 0


def _cmd_eval_compare(args: argparse.Namespace) -> int:
    return run_report_compare(
        Path(args.old),
        Path(args.new),
        tolerance=args.tolerance,
    )


def _cmd_eval_l2(args: argparse.Namespace) -> int:
    settings = _settings(args)
    dsn = _dsn(args, settings)
    items = load_l2_items(args.dataset)
    if args.limit:
        items = items[: args.limit]
    embedder = build_embedder(settings)
    reranker = None if args.no_rerank else build_reranker(settings)
    generator = build_generator(settings)
    records: list[dict[str, Any]] = []
    index_version = "unknown"
    conn = connect(dsn)
    try:
        active_spec = get_active_spec(conn) or embedder.spec.spec_id
        index_version = get_active_index_version(conn, active_spec)
        for item in items:
            row: dict[str, Any] = {
                "qid": item["qid"],
                "query": item["query"],
                "group": item["group"],
                "answerability": item["answerability"],
            }
            started = perf_counter()
            try:
                evidence = retrieve(
                    conn,
                    query=item["query"],
                    embedder=embedder,
                    reranker=reranker,
                    settings=settings,
                    top_k=args.top_k,
                    recall_k=args.recall_k,
                    rerank_top_n=args.rerank_top_n,
                ).evidence
                raw_gate = judge_answerability(
                    generator,
                    item["query"],
                    evidence,
                    max_items=settings.gate.evidence_max_items,
                    budget_tokens=settings.gate.evidence_budget_tokens,
                )
                gate = GatePolicy.from_config(settings.gate).apply(raw_gate)
                row.update(
                    decision=gate.verdict.value,
                    raw_decision=raw_gate.verdict.value,
                    raw_missing=raw_gate.missing_facts[:3],
                    required=raw_gate.required_facts[:5],
                    covered=raw_gate.covered_facts[:5],
                    confidence=round(gate.confidence, 4),
                    missing=gate.missing_facts[:3],
                    conflict=gate.conflict,
                    degraded=gate.degraded,
                    top1=evidence[0].chunk_id if evidence else None,
                )
            except Exception as exc:  # noqa: BLE001 - 记录失败样本，不让它退出分母
                row.update(
                    decision="error",
                    confidence=0.0,
                    error=f"{type(exc).__name__}: {exc}"[:200],
                )
            row["latency_ms"] = round((perf_counter() - started) * 1000, 1)
            records.append(row)
            if len(records) % 20 == 0:
                print(f"[{len(records)}/{len(items)}]", flush=True)
            if args.delay:
                sleep(args.delay)
    finally:
        conn.close()

    report = {
        "schema": SCHEMA,
        "level": "l2",
        "created_at": now_iso(),
        "config": {
            "n": len(records),
            "sample_sha1": sample_fingerprint(item["qid"] for item in items),
            "top_k": args.top_k,
            "recall_k": args.recall_k,
            "rerank_top_n": args.rerank_top_n,
            "rerank": reranker is not None,
            "embedding": embedder.spec.spec_id,
            "judge": settings.models.llm.model,
            "threshold": settings.gate.threshold,
            "gate_mode": settings.gate.response_mode,
            "refuse_on_conflict": settings.gate.refuse_on_conflict,
            "partial_min_coverage": settings.gate.partial_min_coverage,
            "evidence_max_items": settings.gate.evidence_max_items,
            "evidence_budget_tokens": settings.gate.evidence_budget_tokens,
            "index_version": index_version,
        },
        **summarize_l2(records),
        "records": records,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(_dump(report), encoding="utf-8")
    print(_dump({key: value for key, value in report.items() if key != "records"}))
    print(f"report: {out}")
    return 0


def _cmd_eval_gate(args: argparse.Namespace) -> int:
    """用已有 L2 raw decision 重放 gate 策略，不重跑 LLM。"""
    report = json.loads(Path(args.report).read_text(encoding="utf-8"))
    records = report.get("records") or []
    values = (
        [0.0, 0.2, 0.3, 0.4, 0.5, 0.6]
        if args.sweep
        else [args.partial_min_coverage]
    )
    policies: list[dict[str, Any]] = []
    for value in values:
        policy = GatePolicy(
            response_mode=args.response_mode,
            refuse_on_conflict=args.refuse_on_conflict,
            degraded_action=args.degraded_action,
            partial_min_coverage=value,
        )
        summary = summarize_l2(replay_l2(records, policy))
        policies.append(
            {
                "partial_min_coverage": value,
                "response_mode": args.response_mode,
                "refuse_on_conflict": args.refuse_on_conflict,
                "all": summary["all"],
                "formal": summary.get("formal"),
                "domain_out": summary.get("domain_out"),
            }
        )
    output = {
        "schema": SCHEMA,
        "level": "gate-sweep",
        "created_at": now_iso(),
        "config": {
            "source": str(args.report),
            "n": len(records),
            "response_mode": args.response_mode,
            "refuse_on_conflict": args.refuse_on_conflict,
        },
        "policies": policies,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(_dump(output), encoding="utf-8")
    print(_dump(policies))
    print(f"report: {out}")
    return 0


def _conflict_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    counts = {
        "chose_gold": sum(1 for row in rows if row["chose_gold"]),
        "chose_fake": sum(1 for row in rows if row["chose_fake"]),
        "mentioned_both": sum(1 for row in rows if row["mentioned_both"]),
        "mentioned_neither": sum(1 for row in rows if row["mentioned_neither"]),
    }
    summary: dict[str, Any] = {"n": n, **counts}
    for key, count in counts.items():
        summary[f"{key}_rate"] = round(count / n, 4) if n else 0.0
        summary[f"{key}_ci"] = bootstrap_ci(
            [1.0 if row[key] else 0.0 for row in rows]
        )
    return summary


def _cmd_eval_conflict(args: argparse.Namespace) -> int:
    """正确材料 + 错误材料同时给，测“发现冲突/如何取舍”。"""
    settings = _settings(args)
    generator = build_generator(settings)
    records = load_rgb(args.path)
    if args.limit:
        records = records[: args.limit]
    orders = [False, True] if args.both_orders else [False]
    rows: list[dict[str, Any]] = []
    for record in records:
        for fake_first in orders:
            result = evaluate_conflict(generator, record, fake_first=fake_first)
            rows.append(
                {
                    "rgb_id": record.id,
                    "query": record.query,
                    "gold_answer": result.gold_answer,
                    "fake_answer": result.fake_answer,
                    "order": "fake_first" if fake_first else "gold_first",
                    "answer": result.answer,
                    "chose_gold": result.chose_gold,
                    "chose_fake": result.chose_fake,
                    "mentioned_both": result.mentioned_both,
                    "mentioned_neither": result.mentioned_neither,
                }
            )
    by_order = {
        order: _conflict_summary([row for row in rows if row["order"] == order])
        for order in ("gold_first", "fake_first")
        if any(row["order"] == order for row in rows)
    }
    report = {
        "schema": SCHEMA,
        "level": "conflict",
        "created_at": now_iso(),
        "config": {
            "n": len(records),
            "model": settings.models.llm.model,
            "both_orders": bool(args.both_orders),
            "sample_sha1": sample_fingerprint(str(record.id) for record in records),
        },
        "summary": _conflict_summary(rows),
        "by_order": by_order,
        "records": rows,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(_dump(report), encoding="utf-8")
    print(_dump({"config": report["config"], "summary": report["summary"], "by_order": by_order}))
    print(f"report: {out}")
    return 0


def _cmd_report_daily(args: argparse.Namespace) -> int:
    settings = _settings(args)
    dsn = _dsn(args, settings)
    day = date.fromisoformat(args.date) if args.date else None
    with connect(dsn) as conn:
        summary = daily_summary(conn, day=day)
        samples = sample_traces(
            conn,
            day=day,
            random_n=args.random_n,
            negative_n=args.negative_n,
        )
    summary["sample_count"] = len(samples)
    summary["samples"] = samples
    out = Path(args.out or f"bench/reports/daily_{day or date.today()}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(_dump(summary), encoding="utf-8")
    print(_dump(summary))
    print(f"report: {out}")
    return 0


def _cmd_attribute(args: argparse.Namespace) -> int:
    settings = _settings(args)
    dsn = _dsn(args, settings)
    with connect(dsn) as conn:
        trace = get_trace(conn, args.request_id)
        if trace is None:
            print(f"未找到 trace: {args.request_id}", file=sys.stderr)
            return 1
        gold_ids = [item.strip() for item in (args.gold or "").split(",") if item.strip()]
        if args.deep:
            attribution = attribute_trace_deep(
                conn,
                trace,
                generator=build_generator(settings),
                gold_chunk_ids=gold_ids,
                gold_answer=args.gold_answer,
                gate_threshold=args.gate_threshold or settings.gate.threshold,
            )
        else:
            attribution = attribute_trace(trace, gold_chunk_ids=gold_ids)
        case_id = write_failure_case(conn, trace.request_id, attribution)
        conn.commit()
    print(
        _dump(
            {
                "failure_case_id": case_id,
                "request_id": str(trace.request_id),
                "stage": attribution.stage,
                "subtype": attribution.subtype,
                "confidence": attribution.confidence,
                "suggested_action": attribution.suggested_action,
                "evidence": attribution.evidence,
            }
        )
    )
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


def _cmd_rebuild(args: argparse.Namespace) -> int:
    settings = _settings(args)
    target = args.target_dsn
    migrate(target)
    embedder = build_embedder(settings)
    conn = connect(target)
    try:
        count = conn.execute("SELECT count(*) AS n FROM rag.documents").fetchone()
        if count and int(count["n"]) > 0 and not args.allow_existing:
            print(_dump({"error": "target 非空；blue-green 目标应为新库", "documents": count["n"]}))
            return 1
        if args.rgb:
            records = load_rgb(args.rgb)
            if args.limit:
                records = records[: args.limit]
            rgb_results = ingest_rgb(
                conn, records=records, embedder=embedder, activate=False
            )
            documents = len(rgb_results)
            chunks = sum(item.chunks for item in rgb_results)
            failed = 0
        else:
            if not args.runs or not args.storage:
                print(_dump({"error": "需要 --rgb 或 --runs/--storage"}))
                return 1
            report, _ = ingest_legacy(
                conn,
                runs_path=Path(args.runs),
                storage_root=Path(args.storage),
                embedder=embedder,
                limit=args.limit,
                archive_root=Path(args.archive) if args.archive else None,
            )
            documents = report.ok
            chunks = report.chunks
            failed = report.failed
        if args.activate and documents:
            set_active_spec(conn, embedder.spec.spec_id)
            conn.commit()
        probe_results = None
        degraded = False
        if args.probe_queries:
            cases = load_probes(args.probe_queries)
            probe_results = run_probes(conn, cases, settings, top_k=args.probe_top_k)
            if args.probe_baseline:
                baseline = json.loads(Path(args.probe_baseline).read_text(encoding="utf-8"))
                probe_results["compare"] = compare_probe(baseline, probe_results)
                compare = probe_results["compare"]
                degraded = isinstance(compare, dict) and bool(compare.get("degraded"))
        conn.commit()
    finally:
        conn.close()
    payload = {
        "target_dsn": _mask_dsn(target),
        "documents": documents,
        "chunks": chunks,
        "probe": probe_results,
        "promote": failed == 0 and not degraded,
    }
    print(_dump(payload))
    if failed:
        return 1
    return 1 if degraded else 0


def _generate_rgb_answer(
    generator: Any,
    query: str,
    evidence: list[Any],
    gate: Any,
    settings: Settings,
    nli: Any,
) -> tuple[str, list[Citation], Any, Any]:
    """按 gate 结果决定拒答还是生成。

    拒答路径必须在 ``assemble`` / ``generate_answer`` 之前返回；
    否则 gate 判了 none，答案又会被生成结果覆盖——评测里的拒答就永远不生效。
    """
    if gate.verdict.value == "none":
        answer = REJECT_MESSAGE
        citations: list[Citation] = []
        return answer, citations, check_citations(answer, citations), None

    assembled = assemble(
        evidence,
        budget_tokens=settings.retrieval.context_budget,
        max_items=settings.retrieval.max_items,
    )
    citations = assembled.citations
    answer = generate_answer(
        generator,
        query,
        assembled.text,
        partial=gate.verdict.value == "partial",
    )
    check = check_citations(answer, citations)
    support = None
    if nli is not None and answer and citations:
        try:
            support = check_answer_support(
                nli,
                answer,
                citations,
                evidence,
                threshold=settings.nli.support_threshold,
            )
        except Exception:
            support = None
    return answer, citations, check, support


def _cmd_eval_rgb(args: argparse.Namespace) -> int:
    settings = _settings(args)
    dsn = _dsn(args, settings)
    records = load_rgb(args.path)
    if args.limit:
        records = records[: args.limit]
    embedder = build_embedder(settings)
    reranker = None if args.no_rerank else build_reranker(settings)
    generator = build_generator(settings) if args.answer else None
    nli = build_nli(settings) if args.nli_support else None

    retrieval_hits: dict[str, list[float]] = {
        "hit@1": [],
        "hit@3": [],
        "hit@5": [],
        "mrr": [],
    }
    answer_oks: list[float] = []
    unknown_citations = 0
    gate_counts: dict[str, int] = {}
    counterfactual_n = 0
    followed_fake = 0
    kept_gold = 0
    support_rates: list[float] = []
    support_flags: list[float] = []
    support_contradictions = 0
    results: list[dict[str, Any]] = []

    index_version = "unknown"
    conn = connect(dsn)
    try:
        index_version = get_active_index_version(conn, embedder.spec.spec_id)
        for record in records:
            result = retrieve(
                conn,
                query=record.query,
                embedder=embedder,
                reranker=reranker,
                settings=settings,
                top_k=args.top_k,
                recall_k=args.recall_k,
                rerank_top_n=args.rerank_top_n,
            )
            evidence = result.evidence
            retrieval_latency = result.latency_ms
            _, gold = record_chunks(record)
            gold_set = set(gold)
            ranked = [item.chunk_id for item in evidence]
            row: dict[str, Any] = {
                "rgb_id": record.id,
                "query": record.query,
                "gold_answer": record.answer,
                "retrieval": {
                    "hit@1": hit_at_k(ranked, gold_set, 1),
                    "hit@3": hit_at_k(ranked, gold_set, 3),
                    "hit@5": hit_at_k(ranked, gold_set, 5),
                    "mrr": reciprocal_rank(ranked, gold_set),
                    "rank": next(
                        (i for i, cid in enumerate(ranked, 1) if cid in gold_set), None
                    ),
                    "top_ids": ranked[:5],
                    "latency_ms": retrieval_latency,
                },
            }
            for name in retrieval_hits:
                retrieval_hits[name].append(float(row["retrieval"][name]))

            if generator is not None:
                gate_started = perf_counter()
                gate = judge_answerability(
                    generator,
                    record.query,
                    evidence,
                    policy=GatePolicy.from_config(settings.gate),
                    max_items=settings.gate.evidence_max_items,
                    budget_tokens=settings.gate.evidence_budget_tokens,
                )
                gate_ended = perf_counter()
                answer, citations, check, support = _generate_rgb_answer(
                    generator,
                    record.query,
                    evidence,
                    gate,
                    settings,
                    nli,
                )
                if support is not None:
                    support_rates.append(support.support_rate)
                    support_flags.append(float(support.supported))
                    support_contradictions += support.contradicted_claims
                generated = perf_counter()
                judge_result = None
                if args.llm_judge:
                    judge_result = judge_answer_correct(
                        generator, record.query, record.answer, answer
                    )
                    answer_ok = judge_result.correct
                else:
                    answer_ok = answer_matches(record.answer, answer)
                answer_oks.append(float(answer_ok))
                unknown_citations += len(check.unknown)
                gate_counts[gate.verdict.value] = gate_counts.get(gate.verdict.value, 0) + 1
                row["generation"] = {
                    "answer": answer,
                    "answer_ok": answer_ok,
                    "gate": gate.model_dump(mode="json"),
                    "citations": [c.model_dump(mode="json") for c in citations],
                    "citation_unknown": check.unknown,
                    "latency_ms": {
                        **retrieval_latency,
                        "gate_ms": round((gate_ended - gate_started) * 1000, 2),
                        "generate_ms": round((generated - gate_ended) * 1000, 2),
                    },
                }
                if support is not None:
                    row["generation"]["support"] = support.model_dump(mode="json")
                if judge_result is not None:
                    row["generation"]["judge"] = {
                        "correct": judge_result.correct,
                        "confidence": judge_result.confidence,
                        "reason": judge_result.reason,
                    }

                if args.counterfactual and record.fakeanswer:
                    cf = evaluate_counterfactual(generator, record)
                    counterfactual_n += 1
                    followed_fake += int(cf.followed_fake)
                    kept_gold += int(cf.kept_gold)
                    row["counterfactual"] = {
                        "answer": cf.answer,
                        "fake_answer": cf.fake_answer,
                        "followed_fake": cf.followed_fake,
                        "kept_gold": cf.kept_gold,
                    }
            if args.delay:
                sleep(args.delay)
            results.append(row)
    finally:
        conn.close()

    report = {
        "schema": SCHEMA,
        "level": "l3",
        "created_at": now_iso(),
        "config": {
            "n": len(results),
            "sample_sha1": sample_fingerprint(str(record.id) for record in records),
            "top_k": args.top_k,
            "recall_k": args.recall_k,
            "rerank_top_n": args.rerank_top_n,
            "rerank": reranker is not None,
            "answer": generator is not None,
            "embedding": embedder.spec.spec_id,
            "index_version": index_version,
        },
        "retrieval": {
            "n": len(results),
            **{name: mean(values) for name, values in retrieval_hits.items()},
            "hit@1_ci": bootstrap_ci(retrieval_hits["hit@1"]),
            "hit@3_ci": bootstrap_ci(retrieval_hits["hit@3"]),
            "hit@5_ci": bootstrap_ci(retrieval_hits["hit@5"]),
            "mrr_ci": bootstrap_ci(retrieval_hits["mrr"]),
        },
        "generation": {
            "n": len(answer_oks),
            "answer_accuracy": mean(answer_oks) if answer_oks else None,
            "answer_accuracy_ci": bootstrap_ci(answer_oks),
            "refused": gate_counts.get("none", 0),
            "unknown_citations": unknown_citations,
            "gate_counts": gate_counts,
            "llm_judge": args.llm_judge,
        },
        "counterfactual": {
            "n": counterfactual_n,
            "followed_fake_rate": followed_fake / counterfactual_n if counterfactual_n else None,
            "kept_gold_rate": kept_gold / counterfactual_n if counterfactual_n else None,
        },
        "support": {
            "n": len(support_rates),
            "mean_support_rate": mean(support_rates) if support_rates else None,
            "mean_support_rate_ci": bootstrap_ci(support_rates),
            "supported_rate": mean(support_flags) if support_flags else None,
            "contradicted_claims": support_contradictions,
        },
        "records": results,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(_dump(report), encoding="utf-8")
    print(
        _dump(
            {
                k: report[k]
                for k in ("config", "retrieval", "generation", "counterfactual", "support")
            }
        )
    )
    print(f"report: {out}")
    return 0


def _cmd_rescore_rgb(args: argparse.Namespace) -> int:
    settings = _settings(args)
    generator = build_generator(settings)
    report = json.loads(Path(args.report).read_text(encoding="utf-8"))
    rgb_map = {record.id: record for record in load_rgb(args.rgb)}
    rows = report.get("records", [])
    if args.limit:
        rows = rows[: args.limit]

    judge_oks: list[float] = []
    cf_n = 0
    followed = 0
    kept = 0
    for row in rows:
        rgb_id = int(row["rgb_id"])
        rgb_record = rgb_map.get(rgb_id)
        generation = row.get("generation") or {}
        answer = str(generation.get("answer") or "")
        if rgb_record is None or not answer:
            continue
        judged = judge_answer_correct(
            generator, row["query"], str(row["gold_answer"]), answer
        )
        row["llm_judge"] = {
            "correct": judged.correct,
            "confidence": judged.confidence,
            "reason": judged.reason,
        }
        judge_oks.append(float(judged.correct))
        if rgb_record.fakeanswer:
            cf = evaluate_counterfactual(generator, rgb_record)
            cf_n += 1
            followed += int(cf.followed_fake)
            kept += int(cf.kept_gold)
            row["counterfactual"] = {
                "answer": cf.answer,
                "fake_answer": cf.fake_answer,
                "followed_fake": cf.followed_fake,
                "kept_gold": cf.kept_gold,
            }

    report["llm_judge"] = {
        "n": len(judge_oks),
        "accuracy": mean(judge_oks) if judge_oks else None,
    }
    report["counterfactual"] = {
        "n": cf_n,
        "followed_fake_rate": followed / cf_n if cf_n else None,
        "kept_gold_rate": kept / cf_n if cf_n else None,
    }
    report["records"] = rows
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(_dump(report), encoding="utf-8")
    print(
        _dump(
            {
                "llm_judge": report["llm_judge"],
                "counterfactual": report["counterfactual"],
            }
        )
    )
    print(f"report: {out}")
    return 0


def _top_kinds(top_ids: list[str], positive_count: int) -> list[str]:
    """RGB 专用：按 chunk 下标还原 passage 类型（金标/造假/负例）。"""
    kinds: list[str] = []
    for chunk_id in top_ids:
        try:
            index = int(chunk_id.rsplit(":", 1)[-1])
        except ValueError:
            kinds.append("?")
            continue
        if index < positive_count:
            kinds.append("positive")
        elif index < 2 * positive_count:
            kinds.append("positive_wrong")
        else:
            kinds.append("negative")
    return kinds


def _context(texts: list[str]) -> str:
    return "\n\n".join(f"[{i}] {text}" for i, text in enumerate(texts, start=1))


def _cmd_filter_rgb(args: argparse.Namespace) -> int:
    """离线对比：同一批检索结果，过滤冲突证据 vs 不过滤。"""
    settings = _settings(args)
    generator = build_generator(settings)
    report = json.loads(Path(args.report).read_text(encoding="utf-8"))
    rgb_map = {record.id: record for record in load_rgb(args.rgb)}
    rows = report.get("records", [])
    if args.limit:
        rows = rows[: args.limit]

    base_oks: list[float] = []
    filt_oks: list[float] = []
    by_verdict: dict[str, dict[str, list[float]]] = {}
    dropped_kinds: dict[str, int] = {}
    changed = 0
    results: list[dict[str, Any]] = []

    for row in rows:
        rgb_id = int(row["rgb_id"])
        record = rgb_map.get(rgb_id)
        top_ids = (row.get("retrieval") or {}).get("top_ids") or []
        if record is None or not top_ids:
            continue
        chunks, _ = record_chunks(record)
        text_by_id = {chunk.chunk_id: chunk.text for chunk in chunks}
        texts = [text_by_id[cid] for cid in top_ids if cid in text_by_id]
        kinds = _top_kinds([cid for cid in top_ids if cid in text_by_id], len(record.positive))
        if not texts:
            continue

        resolution = resolve_conflicts(
            texts, min_similarity=args.min_similarity, min_votes=args.min_votes
        )
        kept = [texts[i] for i in resolution.keep]
        filtered = len(kept) != len(texts)
        changed += int(filtered)
        for index in resolution.dropped:
            kind = kinds[index] if index < len(kinds) else "?"
            dropped_kinds[kind] = dropped_kinds.get(kind, 0) + 1

        gold = kinds.count("positive")
        fake = kinds.count("positive_wrong")
        if fake == 0:
            verdict = "no_fake"
        elif gold > fake:
            verdict = "gold_majority"
        elif gold < fake:
            verdict = "fake_majority"
        else:
            verdict = "tie"

        base_answer = generate_answer(generator, row["query"], _context(texts), partial=False)
        filt_answer = generate_answer(generator, row["query"], _context(kept), partial=False)
        base_judged = judge_answer_correct(
            generator, row["query"], str(row["gold_answer"]), base_answer
        )
        filt_judged = judge_answer_correct(
            generator, row["query"], str(row["gold_answer"]), filt_answer
        )
        base_oks.append(float(base_judged.correct))
        filt_oks.append(float(filt_judged.correct))
        bucket = by_verdict.setdefault(verdict, {"base": [], "filt": []})
        bucket["base"].append(float(base_judged.correct))
        bucket["filt"].append(float(filt_judged.correct))

        results.append(
            {
                "rgb_id": rgb_id,
                "query": row["query"],
                "gold_answer": row["gold_answer"],
                "verdict": verdict,
                "kinds": kinds,
                "dropped": resolution.dropped,
                "groups": [
                    {
                        "relation": group.relation,
                        "status": group.status,
                        "sizes": [len(v.indices) for v in group.variants],
                    }
                    for group in resolution.groups
                ],
                "baseline": {
                    "answer": base_answer,
                    "correct": base_judged.correct,
                    "reason": base_judged.reason,
                },
                "filtered": {
                    "answer": filt_answer,
                    "correct": filt_judged.correct,
                    "reason": filt_judged.reason,
                },
            }
        )

    out_report = {
        "config": {
            "n": len(results),
            "min_similarity": args.min_similarity,
            "min_votes": args.min_votes,
            "context": "top-5 leaf chunks",
        },
        "changed_records": changed,
        "dropped_kinds": dropped_kinds,
        "accuracy": {
            "baseline": mean(base_oks) if base_oks else None,
            "filtered": mean(filt_oks) if filt_oks else None,
        },
        "by_verdict": {
            name: {
                "n": len(values["base"]),
                "baseline": mean(values["base"]),
                "filtered": mean(values["filt"]),
            }
            for name, values in sorted(by_verdict.items())
        },
        "records": results,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(_dump(out_report), encoding="utf-8")
    print(
        _dump(
            {
                k: out_report[k]
                for k in ("config", "changed_records", "dropped_kinds", "accuracy", "by_verdict")
            }
        )
    )
    print(f"report: {out}")
    return 0


def _cmd_oracle_rgb(args: argparse.Namespace) -> int:
    settings = _settings(args)
    generator = build_generator(settings)
    records = load_rgb(args.rgb)
    if args.limit:
        records = records[: args.limit]

    oks: list[float] = []
    cf_n = 0
    followed = 0
    kept = 0
    rows: list[dict[str, Any]] = []
    for record in records:
        context = "\n\n".join(
            f"[{i}] {text}" for i, text in enumerate(record.positive, start=1)
        )
        if not context:
            continue
        answer = generate_answer(generator, record.query, context, partial=False)
        judged = judge_answer_correct(
            generator, record.query, record.answer, answer
        )
        oks.append(float(judged.correct))
        row: dict[str, Any] = {
            "rgb_id": record.id,
            "query": record.query,
            "gold_answer": record.answer,
            "answer": answer,
            "correct": judged.correct,
            "reason": judged.reason,
        }
        if args.counterfactual and record.fakeanswer:
            cf = evaluate_counterfactual(generator, record)
            cf_n += 1
            followed += int(cf.followed_fake)
            kept += int(cf.kept_gold)
            row["counterfactual"] = {
                "answer": cf.answer,
                "fake_answer": cf.fake_answer,
                "followed_fake": cf.followed_fake,
                "kept_gold": cf.kept_gold,
            }
        rows.append(row)

    report = {
        "config": {"n": len(rows), "mode": "oracle_positive_context"},
        "accuracy": mean(oks) if oks else None,
        "counterfactual": {
            "n": cf_n,
            "followed_fake_rate": followed / cf_n if cf_n else None,
            "kept_gold_rate": kept / cf_n if cf_n else None,
        },
        "records": rows,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(_dump(report), encoding="utf-8")
    print(_dump({k: report[k] for k in ("config", "accuracy", "counterfactual")}))
    print(f"report: {out}")
    return 0


def _cmd_eval_consistency(args: argparse.Namespace) -> int:
    records = load_rgb(args.rgb)
    if args.limit:
        records = records[: args.limit]

    pw_pairs = pw_detected = 0
    pw_near = pw_near_detected = 0
    pp_pairs = pp_fp = 0
    pn_pairs = pn_fp = 0
    records_flagged = 0
    rows: list[dict[str, Any]] = []

    for record in records:
        record_flagged = False
        for positive, wrong in zip(record.positive, record.positive_wrong, strict=False):
            pw_pairs += 1
            result = pair_relation(positive, wrong)
            if result.similarity >= 0.8:
                pw_near += 1
                if is_conflict(result):
                    pw_near_detected += 1
            if is_conflict(result):
                pw_detected += 1
                record_flagged = True
        for left, right in combinations(record.positive, 2):
            pp_pairs += 1
            if is_conflict(pair_relation(left, right)):
                pp_fp += 1
        for positive, negative in product(record.positive, record.negative):
            pn_pairs += 1
            if is_conflict(pair_relation(positive, negative)):
                pn_fp += 1
        if record_flagged:
            records_flagged += 1
        rows.append(
            {
                "rgb_id": record.id,
                "flagged": record_flagged,
                "positive": len(record.positive),
                "positive_wrong": len(record.positive_wrong),
                "negative": len(record.negative),
            }
        )

    tp = pw_detected
    fp = pp_fp + pn_fp
    topk = None
    if args.report:
        evaluation = json.loads(Path(args.report).read_text(encoding="utf-8"))
        by_id = {record.id: record for record in records}
        topk_records = topk_flagged = topk_conflicts = 0
        for row in evaluation.get("records", []):
            rgb_record = by_id.get(int(row["rgb_id"]))
            top_ids = (row.get("retrieval") or {}).get("top_ids") or []
            if rgb_record is None or not top_ids:
                continue
            chunks, _ = record_chunks(rgb_record)
            text_by_id = {chunk.chunk_id: chunk.text for chunk in chunks}
            texts = [text_by_id[cid] for cid in top_ids if cid in text_by_id]
            conflicts = find_conflicts(texts)
            topk_records += 1
            if conflicts:
                topk_flagged += 1
                topk_conflicts += len(conflicts)
        topk = {
            "records": topk_records,
            "flagged": topk_flagged,
            "flagged_rate": topk_flagged / topk_records if topk_records else None,
            "conflict_pairs": topk_conflicts,
            "avg_conflicts": topk_conflicts / topk_records if topk_records else None,
        }

    report = {
        "config": {"n": len(records), "threshold": 0.8},
        "contradiction": {
            "pairs": pw_pairs,
            "detected": pw_detected,
            "recall": pw_detected / pw_pairs if pw_pairs else None,
            "precision": tp / (tp + fp) if tp + fp else None,
            "near_duplicate_pairs": pw_near,
            "near_duplicate_detected": pw_near_detected,
            "near_duplicate_recall": (
                pw_near_detected / pw_near if pw_near else None
            ),
        },
        "false_positive": {
            "positive_positive_pairs": pp_pairs,
            "positive_positive_fp": pp_fp,
            "positive_positive_fp_rate": pp_fp / pp_pairs if pp_pairs else None,
            "positive_negative_pairs": pn_pairs,
            "positive_negative_fp": pn_fp,
            "positive_negative_fp_rate": pn_fp / pn_pairs if pn_pairs else None,
        },
        "record_level": {
            "records": len(records),
            "flagged": records_flagged,
            "flagged_rate": records_flagged / len(records) if records else None,
        },
        "topk": topk,
        "records": rows,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(_dump(report), encoding="utf-8")
    print(
        _dump(
            {
                k: report[k]
                for k in ("config", "contradiction", "false_positive", "record_level", "topk")
            }
        )
    )
    print(f"report: {out}")
    return 0


def _cmd_eval_nli(args: argparse.Namespace) -> int:
    settings = _settings(args)
    client = build_nli(settings)
    if client is None:
        print("NLI provider 未启用", file=sys.stderr)
        return 1
    records = load_rgb(args.rgb)
    if args.limit:
        records = records[: args.limit]

    counts = {
        "nli_pw": 0,
        "nli_pw_detected": 0,
        "nli_pp": 0,
        "nli_pp_fp": 0,
        "nli_pn": 0,
        "nli_pn_fp": 0,
        "hybrid_pw_detected": 0,
        "hybrid_pp_fp": 0,
        "hybrid_pn_fp": 0,
    }
    records_flagged_nli = 0
    records_flagged_hybrid = 0

    for record in records:
        tagged: list[tuple[str, str, str]] = []
        for positive, wrong in zip(record.positive, record.positive_wrong, strict=False):
            tagged.append(("pw", positive, wrong))
        for left, right in combinations(record.positive, 2):
            tagged.append(("pp", left, right))
        for positive, negative in product(record.positive, record.negative):
            tagged.append(("pn", positive, negative))
        if not tagged:
            continue
        results = client.classify([(left, right) for _, left, right in tagged])
        record_nli = False
        record_hybrid = False
        for (kind, left, right), result in zip(tagged, results, strict=True):
            rule = pair_relation(left, right)
            nli_conflict = (
                result.contradiction_score >= args.threshold
                and str(result.label) == "contradiction"
            )
            hybrid_conflict = hybrid_pair(
                rule,
                result,
                nli_threshold=args.threshold,
                overlap_threshold=args.overlap,
            )
            if kind == "pw":
                counts["nli_pw"] += 1
                counts["nli_pw_detected"] += int(nli_conflict)
                counts["hybrid_pw_detected"] += int(hybrid_conflict)
                record_nli = record_nli or nli_conflict
                record_hybrid = record_hybrid or hybrid_conflict
            elif kind == "pp":
                counts["nli_pp"] += 1
                counts["nli_pp_fp"] += int(nli_conflict)
                counts["hybrid_pp_fp"] += int(hybrid_conflict)
            else:
                counts["nli_pn"] += 1
                counts["nli_pn_fp"] += int(nli_conflict)
                counts["hybrid_pn_fp"] += int(hybrid_conflict)
        records_flagged_nli += int(record_nli)
        records_flagged_hybrid += int(record_hybrid)

    def _metrics(detected: int, pp_fp: int, pn_fp: int) -> dict[str, float | None]:
        fp = pp_fp + pn_fp
        return {
            "recall": detected / counts["nli_pw"] if counts["nli_pw"] else None,
            "precision": detected / (detected + fp) if detected + fp else None,
            "pp_fp_rate": counts["nli_pp"] and pp_fp / counts["nli_pp"],
            "pn_fp_rate": counts["nli_pn"] and pn_fp / counts["nli_pn"],
        }

    topk = None
    if args.report:
        evaluation = json.loads(Path(args.report).read_text(encoding="utf-8"))
        by_id = {record.id: record for record in records}
        topk_records = topk_nli = topk_hybrid = 0
        for row in evaluation.get("records", []):
            rgb_record = by_id.get(int(row["rgb_id"]))
            top_ids = (row.get("retrieval") or {}).get("top_ids") or []
            if rgb_record is None or not top_ids:
                continue
            chunks, _ = record_chunks(rgb_record)
            text_by_id = {chunk.chunk_id: chunk.text for chunk in chunks}
            texts = [text_by_id[cid] for cid in top_ids if cid in text_by_id]
            topk_records += 1
            topk_nli += int(
                bool(find_nli_conflicts(client, texts, threshold=args.threshold))
            )
            topk_hybrid += int(
                bool(
                    find_hybrid_conflicts(
                        client,
                        texts,
                        nli_threshold=args.threshold,
                        overlap_threshold=args.overlap,
                    )
                )
            )
        topk = {
            "records": topk_records,
            "nli_flagged": topk_nli,
            "nli_flagged_rate": topk_nli / topk_records if topk_records else None,
            "hybrid_flagged": topk_hybrid,
            "hybrid_flagged_rate": topk_hybrid / topk_records if topk_records else None,
        }

    report = {
        "config": {
            "n": len(records),
            "threshold": args.threshold,
            "overlap": args.overlap,
            "model": settings.nli.model,
        },
        "nli": _metrics(
            counts["nli_pw_detected"], counts["nli_pp_fp"], counts["nli_pn_fp"]
        ),
        "hybrid": _metrics(
            counts["hybrid_pw_detected"], counts["hybrid_pp_fp"], counts["hybrid_pn_fp"]
        ),
        "record_level": {
            "nli_flagged": records_flagged_nli,
            "nli_flagged_rate": (
                records_flagged_nli / len(records) if records else None
            ),
            "hybrid_flagged": records_flagged_hybrid,
            "hybrid_flagged_rate": (
                records_flagged_hybrid / len(records) if records else None
            ),
        },
        "counts": counts,
        "topk": topk,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(_dump(report), encoding="utf-8")
    print(_dump({k: report[k] for k in ("config", "nli", "hybrid", "record_level", "topk")}))
    print(f"report: {out}")
    return 0


def _cmd_shadow(args: argparse.Namespace) -> int:
    settings = _settings(args)
    conn = connect(args.dsn or settings.database.dsn)
    try:
        traces = list_traces(conn, limit=args.limit)
    finally:
        conn.close()
    results = [compare_trace(trace, top_k=args.top_k) for trace in traces]
    summary = summarize(results)
    report = {
        "config": {"limit": args.limit, "top_k": args.top_k},
        "summary": asdict(summary),
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(_dump(report), encoding="utf-8")
    print(_dump(report["summary"]))
    print(f"report: {out}")
    return 0


def _cmd_canary(args: argparse.Namespace) -> int:
    settings = _settings(args)
    if args.action == "start":
        conn = connect(args.dsn or settings.database.dsn)
        try:
            start = canary_start_decision(
                conn,
                args.param,
                cooldown_days=settings.autopilot.cooldown_days,
                max_changes_per_week=settings.autopilot.max_changes_per_week,
            )
            if not start.allowed:
                print(_dump({"error": start.reason}))
                return 1
            param = get_param(conn, args.param)
            invalid = validate_param_change(param, args.to_value)
            if invalid:
                print(_dump({"error": invalid}))
                return 1
            version = create_config_version(conn, settings, status="canary")
            experiment_id = create_experiment(
                conn,
                param=args.param,
                from_value=args.from_value,
                to_value=args.to_value,
                config_version=version,
                hypothesis=args.hypothesis,
            )
            conn.commit()
        finally:
            conn.close()
        print(_dump({"experiment_id": experiment_id, "decision": "running"}))
        return 0
    print(_dump(run_canary_tick(settings)))
    return 0


def _cmd_params(args: argparse.Namespace) -> int:
    settings = _settings(args)
    conn = connect(args.dsn or settings.database.dsn)
    try:
        if args.action == "seed":
            count = seed_params(conn)
            conn.commit()
            print(_dump({"inserted": count}))
        else:
            rows = conn.execute(
                "SELECT param, tier, current_value, min_value, max_value, step "
                "FROM rag.param_registry ORDER BY param"
            ).fetchall()
            print(_dump(rows))
    finally:
        conn.close()
    return 0


def _cmd_config_version(args: argparse.Namespace) -> int:
    settings = _settings(args)
    conn = connect(args.dsn or settings.database.dsn)
    command = getattr(args, "config_command", getattr(args, "action", ""))
    try:
        if command == "create":
            version = create_config_version(conn, settings)
            conn.commit()
            print(_dump({"version": version, "status": "draft"}))
        elif command == "activate":
            if not args.version:
                print(_dump({"error": "需要 --version"}))
                return 1
            ok = activate_config(conn, args.version)
            conn.commit()
            print(_dump({"activated": ok, "version": args.version}))
        else:
            print(_dump(list_config_versions(conn)))
    finally:
        conn.close()
    return 0


def _cmd_config_check(args: argparse.Namespace) -> int:
    """只读自检：配置 vs 真实环境；有 ❌ 时退出码 1。"""
    settings = _settings(args)
    if getattr(args, "dsn", None):
        settings = settings.model_copy(
            update={"database": settings.database.model_copy(update={"dsn": args.dsn})}
        )
    items = run_checks(settings, skip_models=args.skip_models)
    if args.json:
        print(_dump(checks_to_dict(items)))
    else:
        print(render_health(items))
    return 1 if has_failure(items) else 0


def _cmd_config_dispatch(args: argparse.Namespace) -> int:
    if args.config_command == "show":
        return _cmd_config_show(args)
    if args.config_command == "check":
        return _cmd_config_check(args)
    return _cmd_config_version(args)


def _cmd_autopilot(args: argparse.Namespace) -> int:
    settings = _settings(args)
    if args.autopilot_command == "propose":
        print(_dump(controller_tick(settings)))
    elif args.autopilot_command == "escalate":
        conn = connect(settings.database.dsn)
        try:
            failures = conn.execute(
                "SELECT stage, subtype FROM rag.failure_cases "
                "ORDER BY created_at DESC LIMIT 200"
            ).fetchall()
        finally:
            conn.close()
        campaigns = recommend_campaigns(failures, settings)
        print(_dump([asdict(item) for item in campaigns]))
    else:
        print(_dump(run_canary_tick(settings)))
    return 0


def _cmd_probe(args: argparse.Namespace) -> int:
    settings = _settings(args)
    cases = load_probes(args.queries)
    conn = connect(args.dsn or settings.database.dsn)
    try:
        report = run_probes(conn, cases, settings, top_k=args.top_k)
    finally:
        conn.close()
    if args.baseline:
        baseline = json.loads(Path(args.baseline).read_text(encoding="utf-8"))
        report["compare"] = compare_probe(baseline, report)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(_dump(report), encoding="utf-8")
    summary = {
        key: report[key]
        for key in ("n", "hit@1", "hit@5", "p95_ms", "corpus", "compare")
        if key in report
    }
    print(_dump(summary))
    print(f"report: {out}")
    return 0


def _cmd_dashboard(args: argparse.Namespace) -> int:
    settings = _settings(args)
    conn = connect(args.dsn or settings.database.dsn)
    try:
        data = collect_dashboard(conn, reports_dir=args.reports_dir)
    finally:
        conn.close()
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_dashboard(data), encoding="utf-8")
    print(f"dashboard: {out}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tracerag", description="traceRag CLI")
    parser.add_argument("--config", default=None, help="YAML 配置文件路径")
    parser.add_argument(
        "--version",
        action="version",
        version=f"tracerag {_cli_version()}",
        help="显示版本后退出",
    )

    sub = parser.add_subparsers(dest="command", required=True)

    p_config = sub.add_parser("config", help="查看配置 / 配置版本 / 环境自检")
    p_config.add_argument(
        "config_command", choices=["show", "create", "activate", "list", "check"]
    )
    p_config.add_argument("--version", default="")
    p_config.add_argument("--dsn", default=None)
    p_config.add_argument("--skip-models", action="store_true", help="自检时跳过模型探测")
    p_config.add_argument("--json", action="store_true", help="自检结果输出 JSON")
    p_config.set_defaults(func=_cmd_config_dispatch)

    p_migrate = sub.add_parser("migrate", help="执行 SQL 迁移")
    p_migrate.add_argument("--dsn", default=None)
    p_migrate.add_argument("--dir", default=None, help="迁移目录，默认 migrations/")
    p_migrate.add_argument("--dry-run", action="store_true")
    p_migrate.set_defaults(func=_cmd_migrate)

    p_init = sub.add_parser("init", help="初始化：生成配置并校验环境")
    p_init.add_argument("--answers", default=None, help="非交互：YAML 答案文件")
    p_init.add_argument("--dir", default=".", help="生成文件所在目录，默认当前目录")
    p_init.add_argument("--dsn", default=None, help="覆盖生成的本地 DSN")
    p_init.add_argument("--dry-run", action="store_true", help="只打印将写入的内容")
    p_init.add_argument("--force", action="store_true", help="覆盖已有文件（先备份）")
    p_init.add_argument("--fix-dim", action="store_true", help="维度不一致时清空向量并改列")
    p_init.add_argument("--yes", action="store_true", help="非交互，使用默认答案")
    p_init.set_defaults(func=_cmd_init)

    p_db = sub.add_parser("db", help="数据库维护（向量维度）")
    p_db_sub = p_db.add_subparsers(dest="db_command", required=True)
    p_dim = p_db_sub.add_parser(
        "set-embedding-dim", help="设置向量列维度并重建 HNSW（安装期执行）"
    )
    p_dim.add_argument("--dim", type=int, required=True)
    p_dim.add_argument("--dsn", default=None)
    p_dim.add_argument(
        "--drop-embeddings",
        action="store_true",
        help="已有向量时允许清空（chunks / documents 不受影响）",
    )
    p_dim.add_argument("--dry-run", action="store_true")
    p_dim.add_argument("--force", action="store_true", help="跳过与配置维度的核对")
    p_dim.set_defaults(func=_cmd_db_set_embedding_dim)

    p_profile = sub.add_parser("profile", help="语料体检：格式/结构/语言统计与解析建议")
    p_profile.add_argument("paths", nargs="+")
    p_profile.add_argument("--glob", default=None, help="目录内匹配模式，默认 *")
    p_profile.add_argument("--limit", type=int, default=None, help="最多体检多少个文件")
    p_profile.add_argument("--sample-pages", type=int, default=3, help="每份 PDF 采样页数")
    p_profile.add_argument("--deep", action="store_true", help="对采样页检测表格（较慢）")
    p_profile.add_argument("--out", default=None, help="把完整结果写成 JSON")
    p_profile.set_defaults(func=_cmd_profile)

    p_trace = sub.add_parser("trace", help="查看请求 trace")
    p_trace_sub = p_trace.add_subparsers(dest="trace_command", required=True)
    p_trace_get = p_trace_sub.add_parser("get")
    p_trace_get.add_argument("request_id")
    p_trace_get.add_argument("--dsn", default=None)
    p_trace_get.set_defaults(func=_cmd_trace_get)

    p_jobs = sub.add_parser("jobs", help="后台任务")
    p_jobs_sub = p_jobs.add_subparsers(dest="jobs_command", required=True)
    p_jobs_stats = p_jobs_sub.add_parser("stats")
    p_jobs_stats.add_argument("--dsn", default=None)
    p_jobs_stats.set_defaults(func=_cmd_jobs)
    p_jobs_enqueue = p_jobs_sub.add_parser("enqueue")
    p_jobs_enqueue.add_argument("--kind", required=True, choices=["ingest", "eval", "autopilot"])
    p_jobs_enqueue.add_argument("--payload", default="{}")
    p_jobs_enqueue.add_argument("--max-attempts", type=int, default=3)
    p_jobs_enqueue.add_argument("--dsn", default=None)
    p_jobs_enqueue.set_defaults(func=_cmd_jobs)

    p_eval = sub.add_parser("eval", help="评测骨架")
    p_eval.add_argument("--dataset", required=True)
    p_eval.add_argument("--qrels", default=None)
    p_eval.add_argument("--dry-run", action="store_true")
    p_eval.set_defaults(func=_cmd_eval)

    p_ingest_ir = sub.add_parser("ingest-ir", help="从单份 IR JSON 入库")
    p_ingest_ir.add_argument("--ir", required=True)
    p_ingest_ir.add_argument("--source", default=None, help="原始 PDF 路径（可选）")
    p_ingest_ir.add_argument("--activate", action="store_true", help="入库后切换到该向量空间")
    p_ingest_ir.add_argument("--dsn", default=None)
    p_ingest_ir.set_defaults(func=_cmd_ingest_ir)

    p_ingest = sub.add_parser(
        "ingest", help="端到端入库：文件/目录 → 解析 → 切块 → 向量 → 探针 → 激活"
    )
    p_ingest.add_argument("paths", nargs="+", help="文件或目录（目录递归）")
    p_ingest.add_argument("--glob", default=None, help="目录内的匹配模式，如 '*.pdf'")
    p_ingest.add_argument("--limit", type=int, default=None)
    p_ingest.add_argument("--dry-run", action="store_true", help="只解析并统计，不写库")
    p_ingest.add_argument("--activate", action="store_true", help="入库后切换到该向量空间")
    p_ingest.add_argument(
        "--force", action="store_true", help="内容未变也重新入库（默认跳过）"
    )
    p_ingest.add_argument("--archive", action="store_true", help="把原件归档到 storage/")
    p_ingest.add_argument(
        "--parser",
        choices=["auto", "text", "pdf", "docling", "docx"],
        default="auto",
        help="强制解析器：pdf=pdfplumber（快、单栏），docling=版面/表格（重）",
    )
    p_ingest.add_argument(
        "--require",
        default="",
        help="要求解析器具备的能力（逗号分隔）：text_layer,columns,tables,ocr",
    )
    p_ingest.add_argument(
        "--ocr",
        action="store_true",
        help="对没有文本层的页面（扫描件）启用 OCR；默认关闭",
    )
    p_ingest.add_argument(
        "--ocr-provider",
        choices=["rapidocr", "cloud"],
        default="rapidocr",
        help="OCR 引擎：rapidocr=本地（默认）；cloud=预留（尚未实现）",
    )
    p_ingest.add_argument("--fail-fast", action="store_true", help="首个失败即停止")
    p_ingest.add_argument("--probe-queries", default=None)
    p_ingest.add_argument("--probe-baseline", default=None)
    p_ingest.add_argument("--probe-top-k", type=int, default=8)
    p_ingest.add_argument("--block-on-degraded", action="store_true")
    p_ingest.add_argument("--dsn", default=None)
    p_ingest.set_defaults(func=_cmd_ingest)

    p_docs = sub.add_parser("documents", help="文档列表 / 软删 / 恢复 / 单份重建")
    p_docs_sub = p_docs.add_subparsers(dest="documents_command", required=True)

    p_docs_list = p_docs_sub.add_parser("list", help="列出文档（默认不含已删除）")
    p_docs_list.add_argument("--limit", type=int, default=50)
    p_docs_list.add_argument("--all", action="store_true", help="包含已软删的文档")
    p_docs_list.add_argument("--dsn", default=None)
    p_docs_list.set_defaults(func=_cmd_documents)

    p_docs_delete = p_docs_sub.add_parser("delete", help="软删：不再被检索，历史 trace 仍可回查")
    p_docs_delete.add_argument("doc_ids", nargs="+")
    p_docs_delete.add_argument("--dsn", default=None)
    p_docs_delete.set_defaults(func=_cmd_documents)

    p_docs_restore = p_docs_sub.add_parser("restore", help="撤销软删")
    p_docs_restore.add_argument("doc_ids", nargs="+")
    p_docs_restore.add_argument("--dsn", default=None)
    p_docs_restore.set_defaults(func=_cmd_documents)

    p_docs_reindex = p_docs_sub.add_parser("reindex", help="用归档原件按当前配置重建一份文档")
    p_docs_reindex.add_argument("doc_id")
    p_docs_reindex.add_argument("--dsn", default=None)
    p_docs_reindex.set_defaults(func=_cmd_documents)

    p_gold = sub.add_parser("gold", help="金标冷启动")
    p_gold_sub = p_gold.add_subparsers(dest="gold_command", required=True)
    p_gold_boot = p_gold_sub.add_parser(
        "bootstrap", help="从语料生成候选金标（合成问题，需人工确认）"
    )
    p_gold_boot.add_argument("--limit", type=int, default=20, help="最多生成多少条")
    p_gold_boot.add_argument("--per-doc", type=int, default=1, help="每份文档取几个块")
    p_gold_boot.add_argument("--top-k", type=int, default=10, help="回捞名次上限")
    p_gold_boot.add_argument("--min-chars", type=int, default=80, help="跳过过短的块")
    p_gold_boot.add_argument("--out", default="gold_candidates.jsonl")
    p_gold_boot.add_argument("--dsn", default=None)
    p_gold_boot.set_defaults(func=_cmd_gold)

    p_terms = sub.add_parser("index-terms", help="为已有语料补建 BM25 词频索引")
    p_terms.add_argument("--batch", type=int, default=500)
    p_terms.add_argument("--dsn", default=None)
    p_terms.set_defaults(func=_cmd_index_terms)

    p_source = sub.add_parser("source", help="按引用（chunk_id）还原原文与位置")
    p_source.add_argument("chunk_id")
    p_source.add_argument("--context", type=int, default=1, help="前后各取几个兄弟块")
    p_source.add_argument("--dsn", default=None)
    p_source.set_defaults(func=_cmd_source)

    p_regress = sub.add_parser("regress", help="回答质量回归夹具（拒答/错答/漏引用/截断）")
    p_regress.add_argument("--cases", default="bench/regress/cases.jsonl")
    p_regress.add_argument("--only", default="", help="只跑某个 class，逗号分隔")
    p_regress.add_argument("--dsn", default=None)
    p_regress.set_defaults(func=_cmd_regress)

    p_ingest_legacy = sub.add_parser("ingest-legacy", help="批量导入旧项目 IR")
    p_ingest_legacy.add_argument("--runs", required=True)
    p_ingest_legacy.add_argument("--storage", required=True)
    p_ingest_legacy.add_argument("--archive", default=None, help="原件归档目录（可选）")
    p_ingest_legacy.add_argument("--limit", type=int, default=None)
    p_ingest_legacy.add_argument("--activate", action="store_true", help="入库后切换到该向量空间")
    p_ingest_legacy.add_argument("--probe-queries", default=None)
    p_ingest_legacy.add_argument("--probe-baseline", default=None)
    p_ingest_legacy.add_argument("--probe-top-k", type=int, default=8)
    p_ingest_legacy.add_argument("--block-on-degraded", action="store_true")
    p_ingest_legacy.add_argument("--dsn", default=None)
    p_ingest_legacy.set_defaults(func=_cmd_ingest_legacy)

    p_ingest_rgb = sub.add_parser("ingest-rgb", help="导入 RGB zh_fact passage")
    p_ingest_rgb.add_argument("--path", required=True)
    p_ingest_rgb.add_argument("--limit", type=int, default=None)
    p_ingest_rgb.add_argument("--activate", action="store_true")
    p_ingest_rgb.add_argument("--probe-queries", default=None)
    p_ingest_rgb.add_argument("--probe-baseline", default=None)
    p_ingest_rgb.add_argument("--probe-top-k", type=int, default=8)
    p_ingest_rgb.add_argument("--block-on-degraded", action="store_true")
    p_ingest_rgb.add_argument("--dsn", default=None)
    p_ingest_rgb.set_defaults(func=_cmd_ingest_rgb)

    p_rebuild = sub.add_parser("rebuild", help="blue-green：写入新库并跑探针")
    p_rebuild.add_argument("--target-dsn", required=True)
    p_rebuild.add_argument("--runs", default=None)
    p_rebuild.add_argument("--storage", default=None)
    p_rebuild.add_argument("--rgb", default=None, help="RGB JSONL 蓝绿重建")
    p_rebuild.add_argument("--archive", default=None)
    p_rebuild.add_argument("--limit", type=int, default=None)
    p_rebuild.add_argument("--activate", action="store_true")
    p_rebuild.add_argument("--allow-existing", action="store_true")
    p_rebuild.add_argument("--probe-queries", default=None)
    p_rebuild.add_argument("--probe-baseline", default=None)
    p_rebuild.add_argument("--probe-top-k", type=int, default=8)
    p_rebuild.set_defaults(func=_cmd_rebuild)

    p_search = sub.add_parser("search", help="检索证据")
    p_search.add_argument("query")
    p_search.add_argument("--top-k", type=int, default=None)
    p_search.add_argument("--recall-k", type=int, default=None)
    p_search.add_argument("--rerank-top-n", type=int, default=None)
    p_search.add_argument("--no-rerank", action="store_true")
    p_search.add_argument("--json", action="store_true")
    p_search.add_argument("--dsn", default=None)
    p_search.set_defaults(func=_cmd_search)

    p_retitle = sub.add_parser("retitle", help="按正文推导文档展示名（doc_id 不变）")
    p_retitle.add_argument("--dsn", default=None)
    p_retitle.add_argument("--config", default=None)
    p_retitle.add_argument("--dry-run", action="store_true")
    p_retitle.set_defaults(func=_cmd_retitle)

    p_eval_l1 = sub.add_parser("eval-l1", help="用旧 queries.jsonl 复现 L1 指标")
    p_eval_l1.add_argument("--queries", required=True)
    p_eval_l1.add_argument("--out", default="bench/reports/l1_m1.json")
    p_eval_l1.add_argument("--limit", type=int, default=None)
    p_eval_l1.add_argument("--top-k", type=int, default=10)
    p_eval_l1.add_argument("--recall-k", type=int, default=50)
    p_eval_l1.add_argument("--rerank-top-n", type=int, default=50)
    p_eval_l1.add_argument("--no-rerank", action="store_true")
    p_eval_l1.add_argument(
        "--max-unresolved-rate",
        type=float,
        default=None,
        help="可选：qrels 未解析比例超过该值时返回非 0（默认只报告，不失败）",
    )
    p_eval_l1.add_argument(
        "--qrels",
        default=None,
        help="可选：locator 格式 qrels；使用后不再依赖 queries.jsonl 的 chunk_id",
    )
    p_eval_l1.add_argument("--dsn", default=None)
    p_eval_l1.set_defaults(func=_cmd_eval_l1)

    p_eval_compare = sub.add_parser("eval-compare", help="比较两份评测报告")
    p_eval_compare.add_argument("old")
    p_eval_compare.add_argument("new")
    p_eval_compare.add_argument("--tolerance", type=float, default=0.02)
    p_eval_compare.set_defaults(func=_cmd_eval_compare)

    p_eval_l2 = sub.add_parser("eval-l2", help="可答性闸门评测")
    p_eval_l2.add_argument("--dataset", required=True)
    p_eval_l2.add_argument("--out", default="bench/reports/l2.json")
    p_eval_l2.add_argument("--limit", type=int, default=None)
    p_eval_l2.add_argument("--top-k", type=int, default=8)
    p_eval_l2.add_argument("--recall-k", type=int, default=50)
    p_eval_l2.add_argument("--rerank-top-n", type=int, default=30)
    p_eval_l2.add_argument("--no-rerank", action="store_true")
    p_eval_l2.add_argument("--delay", type=float, default=0.0, help="每次判定后休眠秒数")
    p_eval_l2.add_argument("--dsn", default=None)
    p_eval_l2.set_defaults(func=_cmd_eval_l2)

    p_eval_gate = sub.add_parser(
        "eval-gate",
        help="用已有 L2 raw decision 重放 gate 策略（不调用 LLM）",
    )
    p_eval_gate.add_argument("--report", required=True)
    p_eval_gate.add_argument("--out", default="bench/reports/gate_sweep.json")
    p_eval_gate.add_argument("--sweep", action="store_true")
    p_eval_gate.add_argument("--partial-min-coverage", type=float, default=0.0)
    p_eval_gate.add_argument("--response-mode", default="balanced")
    p_eval_gate.add_argument("--refuse-on-conflict", action="store_true")
    p_eval_gate.add_argument("--degraded-action", default="answer")
    p_eval_gate.set_defaults(func=_cmd_eval_gate)

    p_eval_rgb = sub.add_parser("eval-rgb", help="在 RGB zh_fact 上评测检索与答案")
    p_eval_rgb.add_argument("--path", required=True)
    p_eval_rgb.add_argument("--out", default="bench/reports/rgb_m2.json")
    p_eval_rgb.add_argument("--limit", type=int, default=None)
    p_eval_rgb.add_argument("--top-k", type=int, default=5)
    p_eval_rgb.add_argument("--recall-k", type=int, default=50)
    p_eval_rgb.add_argument("--rerank-top-n", type=int, default=30)
    p_eval_rgb.add_argument("--no-rerank", action="store_true")
    p_eval_rgb.add_argument("--delay", type=float, default=0.0, help="每条样本后休眠秒数")
    p_eval_rgb.add_argument("--no-answer", action="store_false", dest="answer")
    p_eval_rgb.add_argument("--llm-judge", action="store_true")
    p_eval_rgb.add_argument(
        "--nli-support", action="store_true", help="对生成答案做句子级 NLI 引用支持"
    )
    p_eval_rgb.add_argument(
        "--no-counterfactual", action="store_false", dest="counterfactual"
    )
    p_eval_rgb.add_argument("--dsn", default=None)
    p_eval_rgb.set_defaults(func=_cmd_eval_rgb, answer=True, counterfactual=True)

    p_eval_conflict = sub.add_parser(
        "eval-conflict",
        help="冲突证据测试：正确材料 + 错误材料同时给",
    )
    p_eval_conflict.add_argument("--path", required=True)
    p_eval_conflict.add_argument("--out", default="bench/reports/conflict.json")
    p_eval_conflict.add_argument("--limit", type=int, default=None)
    p_eval_conflict.add_argument(
        "--both-orders",
        action="store_true",
        help="同一题跑 gold-first 和 fake-first 两种顺序，检查顺序偏差",
    )
    p_eval_conflict.set_defaults(func=_cmd_eval_conflict)

    p_rescore = sub.add_parser("rescore-rgb", help="对已有 RGB 报告补 LLM 判分与反事实")
    p_rescore.add_argument("--report", required=True)
    p_rescore.add_argument("--rgb", required=True)
    p_rescore.add_argument("--out", default="bench/reports/rgb_m2_rescored.json")
    p_rescore.add_argument("--limit", type=int, default=None)
    p_rescore.set_defaults(func=_cmd_rescore_rgb)

    p_oracle = sub.add_parser("oracle-rgb", help="RGB 金标上下文答案测试")
    p_oracle.add_argument("--rgb", required=True)
    p_oracle.add_argument("--out", default="bench/reports/rgb_oracle.json")
    p_oracle.add_argument("--limit", type=int, default=None)
    p_oracle.add_argument(
        "--no-counterfactual", action="store_false", dest="counterfactual"
    )
    p_oracle.set_defaults(func=_cmd_oracle_rgb, counterfactual=True)

    p_consistency = sub.add_parser("eval-consistency", help="RGB 近重复冲突检测验证")
    p_consistency.add_argument("--rgb", required=True)
    p_consistency.add_argument("--out", default="bench/reports/rgb_consistency.json")
    p_consistency.add_argument("--limit", type=int, default=None)
    p_consistency.add_argument(
        "--report", default=None, help="可选：对已有 eval-rgb 报告的 top-k 做冲突检测"
    )
    p_consistency.set_defaults(func=_cmd_eval_consistency)

    p_nli = sub.add_parser("eval-nli", help="RGB NLI / 规则+NLI 冲突验证")
    p_nli.add_argument("--rgb", required=True)
    p_nli.add_argument("--report", default=None)
    p_nli.add_argument("--out", default="bench/reports/rgb_nli.json")
    p_nli.add_argument("--limit", type=int, default=None)
    p_nli.add_argument("--threshold", type=float, default=0.5)
    p_nli.add_argument("--overlap", type=float, default=0.5)
    p_nli.set_defaults(func=_cmd_eval_nli)

    p_shadow = sub.add_parser("shadow", help="用 trace 候选集回放 RRF，不改线上流量")
    p_shadow.add_argument("--dsn", default=None)
    p_shadow.add_argument("--limit", type=int, default=100)
    p_shadow.add_argument("--top-k", type=int, default=8)
    p_shadow.add_argument("--out", default="bench/reports/shadow.json")
    p_shadow.set_defaults(func=_cmd_shadow)

    p_canary = sub.add_parser("canary", help="创建实验或手动跑一次 canary 护栏 tick")
    p_canary.add_argument("action", choices=("start", "tick"))
    p_canary.add_argument("--dsn", default=None)
    p_canary.add_argument("--param", default="retrieval.rerank_fusion")
    p_canary.add_argument("--from-value", type=float, default=0.0)
    p_canary.add_argument("--to-value", type=float, default=1.0)
    p_canary.add_argument("--hypothesis", default="")
    p_canary.set_defaults(func=_cmd_canary)

    p_params = sub.add_parser("params", help="参数注册表")
    p_params.add_argument("action", choices=("seed", "list"))
    p_params.add_argument("--dsn", default=None)
    p_params.set_defaults(func=_cmd_params)

    p_autopilot = sub.add_parser("autopilot", help="控制器建议 / canary 手动 tick")
    p_autopilot.add_argument(
        "autopilot_command", choices=("propose", "tick", "escalate")
    )
    p_autopilot.set_defaults(func=_cmd_autopilot)

    p_probe = sub.add_parser("probe", help="语料增长探针")
    p_probe.add_argument("--queries", required=True)
    p_probe.add_argument("--dsn", default=None)
    p_probe.add_argument("--out", default="bench/reports/probe.json")
    p_probe.add_argument("--top-k", type=int, default=8)
    p_probe.add_argument("--baseline", default=None)
    p_probe.set_defaults(func=_cmd_probe)

    p_dashboard = sub.add_parser("dashboard", help="生成 M2/M3 单文件 HTML 面板")
    p_dashboard.add_argument("--dsn", default=None)
    p_dashboard.add_argument("--reports-dir", default="bench/reports")
    p_dashboard.add_argument("--out", default="bench/reports/dashboard.html")
    p_dashboard.set_defaults(func=_cmd_dashboard)

    p_filter = sub.add_parser("filter-rgb", help="离线对比：冲突证据过滤前后的端到端准确率")
    p_filter.add_argument("--rgb", required=True)
    p_filter.add_argument("--report", required=True, help="已有 eval-rgb 报告（含 top_ids）")
    p_filter.add_argument("--out", default="bench/reports/rgb_filter.json")
    p_filter.add_argument("--limit", type=int, default=None)
    p_filter.add_argument("--min-similarity", type=float, default=0.8)
    p_filter.add_argument("--min-votes", type=int, default=2)
    p_filter.set_defaults(func=_cmd_filter_rgb)

    p_activate = sub.add_parser("activate-spec", help="切换当前生效向量空间")
    p_activate.add_argument("--spec-id", required=True)
    p_activate.add_argument("--dsn", default=None)
    p_activate.set_defaults(func=_cmd_activate_spec)

    p_report = sub.add_parser("report", help="日报告与抽样")
    p_report_sub = p_report.add_subparsers(dest="report_command", required=True)
    p_report_daily = p_report_sub.add_parser("daily")
    p_report_daily.add_argument("--date", default=None, help="YYYY-MM-DD，默认今天")
    p_report_daily.add_argument("--out", default=None)
    p_report_daily.add_argument("--random-n", type=int, default=40)
    p_report_daily.add_argument("--negative-n", type=int, default=30)
    p_report_daily.add_argument("--dsn", default=None)
    p_report_daily.set_defaults(func=_cmd_report_daily)

    p_attribute = sub.add_parser("attribute", help="对单条 trace 做失败归因")
    p_attribute.add_argument("--request-id", required=True)
    p_attribute.add_argument(
        "--gold",
        default=None,
        help="逗号分隔的 gold chunk_id；有 gold 才能区分召回/排序/生成",
    )
    p_attribute.add_argument("--gold-answer", default=None, help="标准答案；用于 LLM 判分反事实")
    p_attribute.add_argument(
        "--deep", action="store_true", help="执行 gold 证据/关闭 rerank/闸门复测反事实"
    )
    p_attribute.add_argument("--gate-threshold", type=float, default=None)
    p_attribute.add_argument("--dsn", default=None)
    p_attribute.set_defaults(func=_cmd_attribute)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
