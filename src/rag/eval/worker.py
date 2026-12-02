"""Eval / Autopilot Worker：APScheduler 定时执行 canary 护栏检查与回滚。"""

from __future__ import annotations

import logging
from dataclasses import asdict
from typing import Any

from apscheduler.schedulers.background import BackgroundScheduler

from rag.core.config import Settings, get_settings
from rag.eval.controller import apply_decision, decide_canary
from rag.eval.experiments import get_experiment
from rag.store.db import connect
from rag.store.traces import list_traces_by_experiment

logger = logging.getLogger("rag.eval")


def tick(settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    if not settings.canary.enabled or not settings.canary.experiment_id:
        return {"status": "disabled"}
    experiment_id = settings.canary.experiment_id
    conn = connect(settings.database.dsn)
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
        return {"status": result.decision, **asdict(result.guardrails), "reason": result.reason}
    finally:
        conn.close()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    scheduler = BackgroundScheduler(timezone="Asia/Shanghai")
    scheduler.add_job(tick, "interval", minutes=5, id="canary_tick", max_instances=1)
    scheduler.start()
    logger.info("eval worker 已启动：canary_tick 每 5 分钟")
    try:
        while True:
            import time

            time.sleep(3600)
    except (KeyboardInterrupt, SystemExit):
        scheduler.shutdown()


if __name__ == "__main__":
    main()
