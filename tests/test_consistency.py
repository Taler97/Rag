from __future__ import annotations

from tracerag.analysis.consistency import Relation, pair_relation


def test_numeric_conflict() -> None:
    result = pair_relation(
        "第六届立法会共有70个议席，经2016年9月4日的选举产生。",
        "第六届立法会共有170个议席，经2016年9月4日的选举产生。",
    )
    assert result.relation is Relation.NUMERIC_CONFLICT


def test_entity_conflict() -> None:
    result = pair_relation(
        "2019年世界军人运动会主办城市：中国湖北省武汉。",
        "2019年世界军人运动会主办城市：中国湖北省成都。",
    )
    assert result.relation is Relation.ENTITY_CONFLICT


def test_unrelated() -> None:
    result = pair_relation(
        "第六届立法会共有70个议席。",
        "风电齿轮箱每运行5000小时需要更换一次润滑油。",
    )
    assert result.relation is Relation.UNRELATED


def test_same_text() -> None:
    text = "2018年城镇新增就业1361万人。"
    assert pair_relation(text, text).relation is Relation.SAME
