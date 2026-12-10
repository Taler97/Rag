"""eval 子模块。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from time import perf_counter, sleep
from typing import Any

from tracerag.answer import (
    REJECT_MESSAGE,
    GatePolicy,
    assemble,
    check_answer_support,
    check_citations,
    generate_answer,
    judge_answerability,
)
from tracerag.core.config import Settings
from tracerag.core.contracts import Citation
from tracerag.eval.counterfactual import evaluate_counterfactual
from tracerag.eval.datasets import load_qrels, load_queries
from tracerag.eval.judge import judge_answer_correct
from tracerag.eval.l2 import load_items as load_l2_items
from tracerag.eval.l2 import replay as replay_l2
from tracerag.eval.l2 import summarize as summarize_l2
from tracerag.eval.locator import resolve_qrels
from tracerag.eval.metrics import hit_at_k, mean, reciprocal_rank
from tracerag.eval.reporting import (
    SCHEMA,
    all_requested_metrics,
    bootstrap_ci,
    metrics_with_ci,
    now_iso,
    sample_fingerprint,
)
from tracerag.eval.rgb import answer_matches
from tracerag.ingestion.rgb import load_rgb, record_chunks
from tracerag.providers.embedding import build_embedder
from tracerag.providers.llm import build_generator
from tracerag.providers.nli import build_nli
from tracerag.providers.rerank import build_reranker
from tracerag.retrieval import retrieve
from tracerag.store.db import connect
from tracerag.store.documents import (
    get_active_index_version,
    get_active_spec,
)

from ..common import _dsn, _dump, _settings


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







