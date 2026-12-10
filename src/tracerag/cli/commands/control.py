"""control 子模块。"""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from pathlib import Path

from tracerag.eval.dashboard import collect_dashboard, render_dashboard
from tracerag.eval.escalation import recommend_campaigns
from tracerag.eval.experiments import canary_start_decision, create_experiment
from tracerag.eval.probes import compare_probe, load_probes, run_probes
from tracerag.eval.registry import (
    create_config_version,
    get_param,
    seed_params,
    validate_param_change,
)
from tracerag.eval.shadow import compare_trace, summarize
from tracerag.eval.worker import controller_tick
from tracerag.eval.worker import tick as run_canary_tick
from tracerag.ingestion.batch import ingest_legacy
from tracerag.ingestion.rgb import ingest_rgb, load_rgb
from tracerag.providers.embedding import build_embedder
from tracerag.store.db import connect
from tracerag.store.documents import (
    set_active_spec,
)
from tracerag.store.migrate import migrate
from tracerag.store.traces import list_traces

from ..common import _dump, _mask_dsn, _settings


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
