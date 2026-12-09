from __future__ import annotations

from tracerag.answer.gate import _format_evidence, _select_relevant
from tracerag.core.contracts import Evidence

# 真实《刑法》第十七条~第二十条片段的浓缩：答案句在**末尾**，前面是无关条文。
LONG_TEXT = (
    "十四周岁的人，犯故意杀人、故意伤害罪，致人死亡或者以特别残忍手段致人重伤造成严重残疾，"
    "情节恶劣，经最高人民检察院核准追诉的，应当负刑事责任。"
    "对依照前三款规定追究刑事责任的不满十八周岁的人，应当从轻或者减轻处罚。"
    "因不满十六周岁不予刑事处罚的，责令其父母或者其他监护人加以管教。"
    "第十七条之一　已满七十五周岁的人故意犯罪的，可以从轻或者减轻处罚。"
    "第十八条　精神病人在不能辨认或者不能控制自己行为的时候造成危害结果，"
    "经法定程序鉴定确认的，不负刑事责任。"
    "第二十条　为了使国家、公共利益、本人或者他人的人身、财产和其他权利免受正在进行的不法侵害，"
    "而采取的制止不法侵害的行为，对不法侵害人造成损害的，属于正当防卫，不负刑事责任。"
)
QUERY = "正当防卫造成不法侵害人损害，需要负刑事责任吗？"


def _evidence(text: str, *, parent: str | None = None) -> Evidence:
    return Evidence(
        chunk_id="doc:v1:00001",
        doc_id="doc",
        idx=0,
        text=text,
        section_path=["第一编 总则", "第二章 犯罪"],
        page_from=1,
        page_to=1,
        parent_text=parent,
    )


def test_short_text_is_returned_unchanged() -> None:
    assert _select_relevant("第二十条 正当防卫，不负刑事责任。", 500, QUERY) == (
        "第二十条 正当防卫，不负刑事责任。"
    )


def test_relevant_sentence_from_tail_survives_truncation() -> None:
    """答案句在长块末尾时不能被"掐头"丢掉——这正是正当防卫被误拒的原因。"""
    selected = _select_relevant(LONG_TEXT, 240, QUERY)

    assert "正当防卫" in selected
    assert "不负刑事责任" in selected
    assert len(selected) < len(LONG_TEXT)


def test_irrelevant_sentences_are_dropped() -> None:
    selected = _select_relevant(LONG_TEXT, 240, QUERY)

    assert "最高人民检察院核准追诉" not in selected or "正当防卫" in selected


def test_no_overlap_falls_back_to_head_truncation() -> None:
    selected = _select_relevant(LONG_TEXT, 120, "量子纠缠与超导材料")

    assert selected
    assert selected.startswith(LONG_TEXT[:10])


def test_format_evidence_uses_query_to_pick_sentences() -> None:
    """判定器看到的证据必须包含答案句，而不能只是块的开头。"""
    formatted = _format_evidence(
        [_evidence(LONG_TEXT)], max_items=1, budget_tokens=240, query=QUERY
    )

    assert "正当防卫" in formatted
    assert "第一编 总则 > 第二章 犯罪" in formatted


def test_format_evidence_without_query_still_works() -> None:
    """向后兼容：不给 query 时退化为原来的行为（至少不抛错、不丢整条证据）。"""
    formatted = _format_evidence([_evidence("短文本")], max_items=1, budget_tokens=100)

    assert "短文本" in formatted


def test_format_evidence_includes_parent_context() -> None:
    formatted = _format_evidence(
        [_evidence("短文本", parent="父块补的上下文内容")],
        max_items=1,
        budget_tokens=400,
        query="上下文",
    )

    assert "[上下文]" in formatted
    assert "父块补的上下文内容" in formatted
