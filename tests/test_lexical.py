from __future__ import annotations

from tracerag.core.contracts import Evidence
from tracerag.retrieval.fusion import rrf_fuse
from tracerag.retrieval.lexical import bm25_scores, term_frequencies, tokenize


def test_cjk_is_tokenized_as_bigrams() -> None:
    assert tokenize("正当防卫") == ["正当", "当防", "防卫"]


def test_latin_and_digits_are_lowercased_words() -> None:
    assert tokenize("Criminal Law 2020") == ["criminal", "law", "2020"]


def test_mixed_text_keeps_both_channels() -> None:
    tokens = tokenize("《刑法》Article 20")
    assert "刑法" in tokens
    assert "article" in tokens


def test_single_cjk_character_stays_whole() -> None:
    assert tokenize("法") == ["法"]


def test_term_frequencies_counts_repeats() -> None:
    counts = term_frequencies("正当防卫 正当防卫")
    assert counts["正当"] == 2
    assert counts["防卫"] == 2
    assert sum(counts.values()) == 6


def test_bm25_prefers_higher_term_frequency() -> None:
    documents = [
        ("more", 10, {"防卫": 3}),
        ("less", 10, {"防卫": 1}),
    ]
    scores = bm25_scores(
        ["防卫"],
        documents,
        document_frequencies={"防卫": 2},
        total_documents=2,
        average_length=10.0,
    )
    assert scores["more"] > scores["less"]


def test_bm25_prefers_rare_term() -> None:
    documents = [
        ("rare", 10, {"防卫": 1, "常见": 1}),
        ("common", 10, {"常见": 1}),
    ]
    scores = bm25_scores(
        ["防卫", "常见"],
        documents,
        document_frequencies={"防卫": 1, "常见": 2},
        total_documents=2,
        average_length=10.0,
    )
    # "防卫"只在 1 个块里出现（idf 更高），"常见"两个块都有（idf 低）
    assert scores["rare"] > scores["common"]


def test_bm25_penalises_longer_documents() -> None:
    documents = [
        ("short", 5, {"防卫": 1}),
        ("long", 500, {"防卫": 1}),
    ]
    scores = bm25_scores(
        ["防卫"],
        documents,
        document_frequencies={"防卫": 2},
        total_documents=2,
        average_length=252.5,
    )
    assert scores["short"] > scores["long"]


def test_bm25_ignores_terms_that_are_not_present() -> None:
    scores = bm25_scores(
        ["不存在"],
        [("a", 10, {"防卫": 1})],
        document_frequencies={"不存在": 0},
        total_documents=1,
        average_length=10.0,
    )
    assert scores == {}


def test_bm25_is_empty_without_documents_or_terms() -> None:
    assert bm25_scores([], [], document_frequencies={}, total_documents=0, average_length=1) == {}
    assert (
        bm25_scores(
            ["防卫"], [], document_frequencies={"防卫": 1}, total_documents=1, average_length=1
        )
        == {}
    )


def _evidence(chunk_id: str, lex: float | None = None) -> Evidence:
    return Evidence(
        chunk_id=chunk_id,
        doc_id="doc",
        idx=0,
        text="x",
        page_from=1,
        page_to=1,
        lex_score=lex,
    )


def test_rrf_fuses_lexical_channel() -> None:
    dense = [_evidence("a"), _evidence("b")]
    lexical = [_evidence("c", 3.0), _evidence("a", 1.5)]

    fused = rrf_fuse(dense, [], lexical=lexical, k=60)

    ids = [item.chunk_id for item in fused]
    # "a" 被两条通道命中，应排在最前
    assert ids[0] == "a"
    assert set(ids) == {"a", "b", "c"}
    # 融合后保留词法分数
    assert next(i for i in fused if i.chunk_id == "a").lex_score == 1.5


def test_rrf_without_lexical_keeps_previous_behaviour() -> None:
    dense = [_evidence("a"), _evidence("b")]
    fused = rrf_fuse(dense, [], k=60)
    assert [item.chunk_id for item in fused] == ["a", "b"]
    assert all(item.lex_score is None for item in fused)


def test_rrf_returns_lexical_only_when_other_channels_empty() -> None:
    lexical = [_evidence("c", 2.0)]
    fused = rrf_fuse([], [], lexical=lexical, k=60)
    assert [item.chunk_id for item in fused] == ["c"]
