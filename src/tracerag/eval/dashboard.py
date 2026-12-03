"""最小可视化：从 DB + 报告生成单文件 HTML 面板。"""

from __future__ import annotations

import html
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from psycopg import Connection


def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1))))], 2)


def _load_report(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def collect_dashboard(
    conn: Connection[dict],
    *,
    reports_dir: str | Path = "bench/reports",
) -> dict[str, Any]:
    traces = conn.execute(
        "SELECT latency_ms, cost_cny, gate, arm FROM rag.request_traces "
        "ORDER BY created_at DESC LIMIT 1000"
    ).fetchall()
    latencies = [
        float(row["latency_ms"].get("total_ms", 0.0))
        for row in traces
        if isinstance(row.get("latency_ms"), dict)
    ]
    gate_counts = conn.execute(
        "SELECT COALESCE(gate->>'verdict', 'missing') AS verdict, count(*) AS n "
        "FROM rag.request_traces GROUP BY 1 ORDER BY n DESC"
    ).fetchall()
    arm_counts = conn.execute(
        "SELECT COALESCE(arm, 'control') AS arm, count(*) AS n "
        "FROM rag.request_traces GROUP BY 1 ORDER BY n DESC"
    ).fetchall()
    experiments = conn.execute(
        "SELECT id::text, param, decision, canary_metrics, started_at, ended_at "
        "FROM rag.experiments ORDER BY started_at DESC LIMIT 10"
    ).fetchall()
    failures = conn.execute(
        "SELECT stage, subtype, count(*) AS n FROM rag.failure_cases "
        "GROUP BY 1, 2 ORDER BY n DESC LIMIT 10"
    ).fetchall()
    configs = conn.execute(
        "SELECT version, status, created_at FROM rag.config_versions "
        "ORDER BY created_at DESC LIMIT 5"
    ).fetchall()
    params = conn.execute("SELECT count(*) AS n FROM rag.param_registry").fetchone()
    root = Path(reports_dir)
    reports = {
        name: _load_report(root / f"{name}.json")
        for name in ("probe_baseline_30", "probe_x3_30", "l2_rrf_gate_bootstrap")
    }
    return {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "traces": {
            "n": len(traces),
            "p95_ms": _p95(latencies),
            "avg_cost_cny": round(
                sum(float(row["cost_cny"] or 0.0) for row in traces) / len(traces), 6
            )
            if traces
            else 0.0,
        },
        "gate_counts": gate_counts,
        "arm_counts": arm_counts,
        "experiments": experiments,
        "failures": failures,
        "configs": configs,
        "param_count": int(params["n"]) if params else 0,
        "reports": reports,
    }


def _table(headers: list[str], rows: list[list[Any]]) -> str:
    head = "".join(f"<th>{html.escape(str(item))}</th>" for item in headers)
    body = "".join(
        "<tr>" + "".join(f"<td>{html.escape(str(cell))}</td>" for cell in row) + "</tr>"
        for row in rows
    )
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def render_dashboard(data: dict[str, Any], *, refresh_seconds: int = 0) -> str:
    traces = data["traces"]
    cards = [
        ("trace 数", traces["n"]),
        ("p95 延迟", f"{traces['p95_ms']} ms"),
        ("平均成本", f"¥{traces['avg_cost_cny']}"),
        ("实验数", len(data["experiments"])),
        ("参数数", data["param_count"]),
    ]
    card_html = "".join(
        f"<div class='card'><div class='k'>{html.escape(str(k))}</div>"
        f"<div class='v'>{html.escape(str(v))}</div></div>"
        for k, v in cards
    )
    gate_rows = [[row["verdict"], row["n"]] for row in data["gate_counts"]]
    arm_rows = [[row["arm"], row["n"]] for row in data["arm_counts"]]
    exp_rows = []
    for row in data["experiments"]:
        metrics = row.get("canary_metrics") or {}
        exp_rows.append(
            [
                row["id"][:8],
                row["param"],
                row["decision"],
                metrics.get("treatment_n", ""),
                metrics.get("control_n", ""),
                metrics.get("answer_lift", ""),
                metrics.get("p_value", ""),
                str(row["started_at"])[:19],
            ]
        )
    failure_rows = [[row["stage"], row["subtype"], row["n"]] for row in data["failures"]]
    config_rows = [
        [row["version"], row["status"], str(row["created_at"])[:19]]
        for row in data["configs"]
    ]
    probe_rows = []
    for name in ("probe_baseline_30", "probe_x3_30"):
        report = data["reports"].get(name)
        if report:
            probe_rows.append(
                [
                    name,
                    report.get("n", ""),
                    report.get("hit@1", ""),
                    report.get("hit@5", ""),
                    report.get("p95_ms", ""),
                    (report.get("compare") or {}).get("degraded", ""),
                ]
            )
    refresh = (
        f'<meta http-equiv="refresh" content="{refresh_seconds}">'
        if refresh_seconds > 0
        else ""
    )
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
{refresh}
<title>traceRag 质量面板</title>
<style>
body{{font-family:system-ui,-apple-system,Segoe UI,sans-serif;margin:24px;
background:#f6f7f9;color:#20242a}}
h1{{margin:0 0 4px}} .muted{{color:#68707c;font-size:13px;margin-bottom:16px}}
.cards{{display:flex;gap:12px;flex-wrap:wrap;margin:16px 0}}
.card{{background:#fff;border:1px solid #e3e6ea;border-radius:10px;
padding:14px 18px;min-width:120px}}
.card .k{{font-size:12px;color:#68707c}} .card .v{{font-size:24px;font-weight:650;margin-top:4px}}
h2{{margin:26px 0 8px;font-size:18px}}
table{{border-collapse:collapse;width:100%;background:#fff;border:1px solid #e3e6ea}}
th,td{{padding:8px 10px;border-bottom:1px solid #edf0f2;text-align:left;font-size:13px}}
th{{background:#fafbfc;color:#4b5563}} tr:last-child td{{border-bottom:0}}
</style></head><body>
<h1>traceRag 质量面板</h1>
<div class="muted">生成时间：{html.escape(data["generated_at"])} · 只读快照</div>
<div class="cards">{card_html}</div>
<h2>Gate 分布</h2>{_table(["verdict", "n"], gate_rows)}
<h2>Canary arm</h2>{_table(["arm", "n"], arm_rows)}
<h2>最近实验</h2>{_table(
    ["id", "param", "decision", "treatment_n", "control_n", "answer_lift", "p_value", "started_at"],
    exp_rows,
)}
<h2>Top 失败类型</h2>{_table(["stage", "subtype", "n"], failure_rows)}
<h2>配置版本</h2>{_table(["version", "status", "created_at"], config_rows)}
<h2>探针</h2>{_table(["report", "n", "hit@1", "hit@5", "p95_ms", "degraded"], probe_rows)}
</body></html>"""


__all__ = ["collect_dashboard", "render_dashboard"]
