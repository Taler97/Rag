from __future__ import annotations

from tracerag.eval.dashboard import render_dashboard


def test_render_dashboard_escapes_and_contains_sections() -> None:
    data = {
        "generated_at": "2026-12-03T00:00:00+00:00",
        "traces": {"n": 3, "p95_ms": 1200.0, "avg_cost_cny": 0.01},
        "gate_counts": [{"verdict": "full", "n": 2}],
        "arm_counts": [{"arm": "control", "n": 2}],
        "experiments": [],
        "failures": [{"stage": "retrieval", "subtype": "<script>", "n": 1}],
        "configs": [],
        "param_count": 7,
        "reports": {
            "probe_baseline_30": {
                "n": 30,
                "hit@1": 0.63,
                "hit@5": 0.9,
                "p95_ms": 1200,
            }
        },
    }
    page = render_dashboard(data)
    assert "traceRag 质量面板" in page
    assert "gate" in page.lower() or "Gate" in page
    assert "&lt;script&gt;" in page
    assert "probe_baseline_30" in page
    assert 'http-equiv="refresh"' not in page

    refreshed = render_dashboard(data, refresh_seconds=7)
    assert 'http-equiv="refresh" content="7"' in refreshed
