"""参数注册表与配置版本：给 canary 提供范围校验和可回放锚点。"""

from __future__ import annotations

from typing import Any

from psycopg import Connection
from psycopg.types.json import Jsonb

from tracerag.core.config import Settings

DEFAULT_PARAMS: list[dict[str, Any]] = [
    {
        "param": "retrieval.recall_k",
        "tier": "hot",
        "current_value": 50,
        "min_value": 30,
        "max_value": 150,
        "step": 10,
    },
    {
        "param": "retrieval.ef_search",
        "tier": "hot",
        "current_value": 64,
        "min_value": 40,
        "max_value": 256,
        "step": 8,
    },
    {
        "param": "retrieval.rerank_top_n",
        "tier": "hot",
        "current_value": 30,
        "min_value": 10,
        "max_value": 50,
        "step": 5,
    },
    {
        "param": "gate.threshold",
        "tier": "hot",
        "current_value": 0.55,
        "min_value": 0.45,
        "max_value": 0.65,
        "step": 0.01,
    },
    {
        "param": "retrieval.context_budget",
        "tier": "hot",
        "current_value": 6000,
        "min_value": 4000,
        "max_value": 10000,
        "step": 500,
    },
    {
        "param": "retrieval.max_items",
        "tier": "hot",
        "current_value": 8,
        "min_value": 5,
        "max_value": 12,
        "step": 1,
    },
    {
        "param": "retrieval.rrf_rerank_weight",
        "tier": "warm",
        "current_value": 2.0,
        "min_value": 0.0,
        "max_value": 5.0,
        "step": 0.5,
    },
]


def seed_params(conn: Connection[dict]) -> int:
    inserted = 0
    for item in DEFAULT_PARAMS:
        row = conn.execute(
            """
            INSERT INTO rag.param_registry
                (param, tier, current_value, min_value, max_value, step, unit)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (param) DO NOTHING
            RETURNING param
            """,
            (
                item["param"],
                item["tier"],
                item["current_value"],
                item["min_value"],
                item["max_value"],
                item["step"],
                item.get("unit", ""),
            ),
        ).fetchone()
        inserted += int(row is not None)
    return inserted


def get_param(conn: Connection[dict], param: str) -> dict[str, Any] | None:
    return conn.execute(
        "SELECT * FROM rag.param_registry WHERE param = %s",
        (param,),
    ).fetchone()


def validate_param_change(param: dict[str, Any] | None, to_value: float) -> str | None:
    if param is None:
        return "参数未注册，先执行 tracerag params seed"
    low = param.get("min_value")
    high = param.get("max_value")
    step = param.get("step")
    if low is not None and to_value < float(low):
        return f"目标值 {to_value} 低于下限 {low}"
    if high is not None and to_value > float(high):
        return f"目标值 {to_value} 高于上限 {high}"
    if step and float(step) > 0 and low is not None:
        units = (to_value - float(low)) / float(step)
        if abs(units - round(units)) > 1e-8:
            return f"目标值 {to_value} 不在步长 {step} 上"
    return None


def create_config_version(
    conn: Connection[dict],
    settings: Settings,
    *,
    status: str = "draft",
) -> str:
    version = settings.config_version
    parent = conn.execute(
        "SELECT version FROM rag.config_versions WHERE status = 'active' LIMIT 1"
    ).fetchone()
    conn.execute(
        """
        INSERT INTO rag.config_versions (version, config, parent_version, status, created_by)
        VALUES (%s, %s, %s, %s, 'agent')
        ON CONFLICT (version) DO NOTHING
        """,
        (
            version,
            Jsonb(settings.model_dump(mode="json")),
            parent["version"] if parent else None,
            status,
        ),
    )
    return version


def activate_config(conn: Connection[dict], version: str) -> bool:
    exists = conn.execute(
        "SELECT 1 FROM rag.config_versions WHERE version = %s", (version,)
    ).fetchone()
    if exists is None:
        return False
    conn.execute(
        "UPDATE rag.config_versions SET status = 'retired' "
        "WHERE status = 'active' AND version <> %s",
        (version,),
    )
    conn.execute(
        "UPDATE rag.config_versions SET status = 'active' WHERE version = %s",
        (version,),
    )
    return True


def list_config_versions(conn: Connection[dict], *, limit: int = 20) -> list[dict[str, Any]]:
    return conn.execute(
        """
        SELECT version, parent_version, status, created_by, created_at
        FROM rag.config_versions
        ORDER BY created_at DESC
        LIMIT %s
        """,
        (limit,),
    ).fetchall()


__all__ = [
    "DEFAULT_PARAMS",
    "activate_config",
    "create_config_version",
    "get_param",
    "list_config_versions",
    "seed_params",
    "validate_param_change",
]
