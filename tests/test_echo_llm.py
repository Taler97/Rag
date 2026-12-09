from __future__ import annotations

import json

from tracerag.answer.generate import generate_answer
from tracerag.core.config import Settings
from tracerag.providers.llm import build_generator
from tracerag.providers.llm.echo import EchoGenerator


def test_echo_judge_returns_parsable_json() -> None:
    generator = EchoGenerator()
    raw = generator.complete([{"role": "user", "content": "判断"}], json_mode=True)

    payload = json.loads(raw)
    assert payload["verdict"] == "partial"
    assert payload["missing_facts"]


def test_echo_answer_keeps_citation_markers() -> None:
    generator = EchoGenerator()
    context = "[1] 页 1-1: 新型储能规模约为五千万千瓦。\n[2] 页 2-2: 由安全部解释。"

    answer = generate_answer(generator, "规模是多少？", context)

    assert "[1]" in answer
    assert "五千万千瓦" in answer


def test_echo_is_selectable_by_provider() -> None:
    settings = Settings(models={"llm": {"provider": "echo", "model": "echo"}})

    generator = build_generator(settings)

    assert isinstance(generator, EchoGenerator)
    assert generator.model_id == "echo"


def test_echo_answer_is_deterministic() -> None:
    generator = EchoGenerator()
    first = generator.complete([{"role": "user", "content": "证据片段：\n[1] 内容\n\n问题：问"}])
    second = generator.complete([{"role": "user", "content": "证据片段：\n[1] 内容\n\n问题：问"}])

    assert first == second
