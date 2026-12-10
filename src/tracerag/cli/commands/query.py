"""query 子模块。"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from tracerag.eval.attribution import attribute_trace
from tracerag.eval.attribution_deep import attribute_trace_deep
from tracerag.eval.sampler import daily_summary, sample_traces
from tracerag.providers.embedding import build_embedder
from tracerag.providers.llm import build_generator
from tracerag.providers.rerank import build_reranker
from tracerag.retrieval import retrieve
from tracerag.store.db import connect
from tracerag.store.failures import write_failure_case
from tracerag.store.jobs import PgJobQueue
from tracerag.store.traces import get_trace

from ..common import _dsn, _dump, _settings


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
