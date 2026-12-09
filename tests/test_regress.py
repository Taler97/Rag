from __future__ import annotations

import json
from pathlib import Path

import pytest

from tracerag.eval.regress import CLASSES, Case, check_evidence, load_cases


def _write(path: Path, rows: list[dict]) -> Path:
    path.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
        encoding="utf-8",
    )
    return path


def test_load_cases_skips_comments(tmp_path: Path) -> None:
    path = tmp_path / "cases.jsonl"
    path.write_text(
        "// 注释行\n"
        + json.dumps({"id": "a", "class": "truncation", "query": "q"}, ensure_ascii=False)
        + "\n",
        encoding="utf-8",
    )

    cases = load_cases(path)

    assert len(cases) == 1
    assert cases[0].id == "a"


def test_load_cases_parses_all_fields(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "c.jsonl",
        [
            {
                "id": "x",
                "class": "wrong-answer",
                "query": "问什么",
                "expect_verdict": ["full", "partial"],
                "must_contain": ["三年以下"],
                "must_cite": True,
            }
        ],
    )

    case = load_cases(path)[0]

    assert case.klass == "wrong-answer"
    assert case.expect_verdicts == ("full", "partial")
    assert case.must_contain == ("三年以下",)
    assert case.must_cite is True


def test_unknown_class_is_rejected(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "bad.jsonl", [{"id": "x", "class": "猜的", "query": "q"}]
    )

    with pytest.raises(ValueError) as excinfo:
        load_cases(path)
    assert "未知的 class" in str(excinfo.value)


def test_all_declared_classes_are_supported() -> None:
    assert set(CLASSES) == {"truncation", "refusal", "wrong-answer", "missing-citation"}


def test_check_evidence_reports_missing_phrases() -> None:
    case = Case(
        id="t",
        klass="truncation",
        query="q",
        must_evidence_contain=("正当防卫", "不负刑事责任"),
    )

    reasons = check_evidence(case, "证据里只有正当防卫")

    assert len(reasons) == 1
    assert "不负刑事责任" in reasons[0]


def test_check_evidence_passes_when_all_present() -> None:
    case = Case(
        id="t", klass="truncation", query="q", must_evidence_contain=("正当防卫",)
    )

    assert check_evidence(case, "属于正当防卫，不负刑事责任") == []


def test_repo_cases_file_is_valid() -> None:
    """仓库里那份夹具必须始终可解析——它是别人改完之后第一个跑的东西。"""
    root = Path(__file__).resolve().parents[1]
    cases = load_cases(root / "bench" / "regress" / "cases.jsonl")

    assert len(cases) >= 6
    assert {case.klass for case in cases} == set(CLASSES)
    ids = [case.id for case in cases]
    assert len(ids) == len(set(ids)), "用例 id 不能重复"
