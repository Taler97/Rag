"""冲突过滤：投票裁决只在有唯一多数时生效。"""

from __future__ import annotations

from tracerag.answer.conflict import find_claim_groups, resolve_conflicts

GOLD_A = "第六届立法会共有70个议席，经2016年9月4日的选举产生。"
GOLD_B = "第六届立法会共有70个议席，经2016年9月4日的选举产生。"
FAKE = "第六届立法会共有170个议席，经2016年9月4日的选举产生。"


def test_drops_minority_variant() -> None:
    texts = [GOLD_A, FAKE, GOLD_B]
    resolution = resolve_conflicts(texts)
    assert resolution.dropped == [1]
    assert resolution.keep == [0, 2]
    assert [group.status for group in resolution.groups] == ["resolved"]


def test_tie_keeps_everything() -> None:
    resolution = resolve_conflicts([GOLD_A, FAKE])
    assert resolution.dropped == []
    assert resolution.keep == [0, 1]


def test_unrelated_texts_untouched() -> None:
    texts = ["比赛在武汉举行。", "球队成立于1995年。", "基金收益率是3.2%。"]
    resolution = resolve_conflicts(texts)
    assert resolution.dropped == []
    assert resolution.groups == []


def test_min_votes_blocks_single_support() -> None:
    resolution = resolve_conflicts([GOLD_A, FAKE, GOLD_B], min_votes=3)
    assert resolution.dropped == []


def test_claim_groups_report_variant_sizes() -> None:
    groups = find_claim_groups([GOLD_A, FAKE, GOLD_B])
    assert len(groups) == 1
    assert [len(v.indices) for v in groups[0].variants] == [2, 1]
