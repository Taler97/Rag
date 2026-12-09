from __future__ import annotations

import json
from pathlib import Path

from tracerag.eval.gold_bootstrap import (
    GoldCandidate,
    build_messages,
    parse_question,
)


class _FakeGenerator:
    model_id = "fake-llm"

    def __init__(self, replies: list[str]) -> None:
        self.replies = replies
        self.calls: list[list[dict[str, str]]] = []

    def complete(self, messages, *, json_mode=False, temperature=None, max_tokens=None):  # noqa: ANN001
        self.calls.append(messages)
        return self.replies.pop(0) if self.replies else '{"question": ""}'


def test_prompt_contains_chunk_text() -> None:
    messages = build_messages("安全部负责解释本制度。")

    assert messages[0]["role"] == "system"
    assert "安全部负责解释本制度。" in messages[1]["content"]
    assert "JSON" in messages[1]["content"]


def test_parse_question_handles_json_and_fences() -> None:
    assert parse_question('{"question": "这份制度由谁解释？"}') == "这份制度由谁解释？"
    assert (
        parse_question('```json\n{"question": "适用对象是谁？"}\n```') == "适用对象是谁？"
    )


def test_parse_question_falls_back_to_first_line() -> None:
    assert parse_question("储能规模是多少？\n说明：……") == "储能规模是多少？"


def test_parse_question_returns_none_for_empty() -> None:
    assert parse_question("") is None
    assert parse_question('{"question": ""}') is None


def test_candidate_row_is_self_describing() -> None:
    candidate = GoldCandidate(
        query="这份制度由谁解释？",
        chunk_id="doc_abc:v1:00001",
        doc_id="doc_abc",
        page=3,
        rank=2,
        accepted=True,
    )

    row = candidate.to_row("fake-llm")

    assert row["synthetic"] is True
    assert row["accepted"] is True
    assert row["rank"] == 2
    assert row["model"] == "fake-llm"
    assert "created_at" in row
    # 能直接写成 JSONL
    assert json.loads(json.dumps(row))["chunk_id"] == "doc_abc:v1:00001"


def test_sample_chunks_respects_per_doc(tmp_path: Path) -> None:
    """用假连接验证抽样 SQL 的返回结构与 per_doc 语义。"""

    class _Row(dict):
        pass

    class _FakeConn:
        def __init__(self, rows: list[dict]) -> None:
            self.rows = rows
            self.sql = ""

        def execute(self, sql, params):  # noqa: ANN001
            self.sql = sql
            self.params = params

            class _Cursor:
                def __init__(self, rows):  # noqa: ANN001
                    self._rows = rows

                def fetchall(self):  # noqa: ANN201
                    return [_Row(r) for r in self._rows]

            return _Cursor(self.rows)

    rows = [
        {"chunk_id": "a:1", "doc_id": "a", "page_from": 1, "text": "x" * 100},
        {"chunk_id": "a:2", "doc_id": "a", "page_from": 2, "text": "y" * 100},
        {"chunk_id": "b:1", "doc_id": "b", "page_from": 1, "text": "z" * 100},
    ]

    from tracerag.eval.gold_bootstrap import sample_chunks

    picked = sample_chunks(_FakeConn(rows), per_doc=1)  # type: ignore[arg-type]

    assert [item["chunk_id"] for item in picked] == ["a:1", "b:1"]
