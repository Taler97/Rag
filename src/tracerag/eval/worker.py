"""Eval / Autopilot Worker：canary 护栏、shadow 回放与单实例锁。"""

from __future__ import annotations

import logging
from dataclasses import asdict
from pathlib import Path
from typing import Any

from apscheduler.schedulers.background import BackgroundScheduler

from tracerag.core.config import Settings, get_settings
from tracerag.eval.controller import apply_decision, decide_canary
from tracerag.eval.controllers import propose_controllers
from tracerag.eval.experiments import get_experiment
from tracerag.eval.shadow import compare_trace, summarize
from tracerag.store.db import connect
from tracerag.store.traces import list_traces, list_traces_by_experiment

logger = logging.getLogger("tracerag.eval")
_LOCK_ID = 0x5241474D32  # "RAGM2"


def _try_lock(conn: Any) -> bool:
    row = conn.execute("SELECT pg_try_advisory_lock(%s) AS ok", (_LOCK_ID,)).fetchone()
    return bool(row and row["ok"])


def _unlock(conn: Any) -> None:
    conn.execute("SELECT pg_advisory_unlock(%s)", (_LOCK_ID,))


def tick(settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    if not settings.canary.enabled or not settings.canary.experiment_id:
        return {"status": "disabled"}
    experiment_id = settings.canary.experiment_id
    conn = connect(settings.database.dsn)
    try:
        if not _try_lock(conn):
            return {"status": "locked", "experiment_id": experiment_id}
        try:
            experiment = get_experiment(conn, experiment_id)
            if experiment is None or experiment.get("decision") != "running":
                return {"status": "not_running", "experiment_id": experiment_id}
            traces = list_traces_by_experiment(conn, experiment_id, limit=2000)
            result = decide_canary(
                traces, settings.autopilot, experiment_id=experiment_id
            )
            if result.decision != "running":
                apply_decision(
                    conn,
                    experiment_id=experiment_id,
                    result=result,
                    rollback_version=experiment.get("config_version"),
                )
                conn.commit()
            return {
                "status": result.decision,
                **asdict(result.guardrails),
                "reason": result.reason,
            }
        finally:
            _unlock(conn)
    finally:
        conn.close()


def shadow_tick(settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    conn = connect(settings.database.dsn)
    try:
        traces = list_traces(conn, limit=500)
    finally:
        conn.close()
    results = [compare_trace(trace, top_k=8) for trace in traces]
    summary = summarize(results)
    out = Path("bench/reports/shadow_worker.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(asdict_json({"summary": asdict(summary)}), encoding="utf-8")
    return {"status": "ok", "n": summary.n, "changed": summary.changed, "report": str(out)}


def controller_tick(settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    conn = connect(settings.database.dsn)
    try:
        traces = list_traces(conn, limit=500)
        failures = conn.execute(
            "SELECT stage, subtype FROM rag.failure_cases ORDER BY created_at DESC LIMIT 200"
        ).fetchall()
    finally:
        conn.close()
    proposals = propose_controllers(traces, failures, settings)
    for proposal in proposals:
        logger.info(
            "proposal %s %.2f -> %.2f: %s",
            proposal.param,
            proposal.from_value,
            proposal.to_value,
            proposal.reason,
        )
    return {"status": "ok", "proposals": [asdict(item) for item in proposals]}


def asdict_json(value: dict[str, Any]) -> str:
    import json

    return json.dumps(value, ensure_ascii=False, indent=2, default=str)


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    scheduler = BackgroundScheduler(timezone=get_settings().app.timezone)
    scheduler.add_job(tick, "interval", minutes=5, id="canary_tick", max_instances=1)
    scheduler.add_job(shadow_tick, "interval", hours=6, id="shadow_tick", max_instances=1)
    scheduler.add_job(controller_tick, "interval", hours=6, id="controller_tick", max_instances=1)
    scheduler.start()
    logger.info("eval worker 已启动：canary_tick 5min，shadow_tick 6h")
    try:
        import time

        while True:
            time.sleep(3600)
    except (KeyboardInterrupt, SystemExit):
        scheduler.shutdown()


if __name__ == "__main__":
    main()
