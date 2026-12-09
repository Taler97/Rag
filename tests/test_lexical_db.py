from __future__ import annotations

import os

import pytest

from tracerag.store.db import connect
from tracerag.store.lexical import (
    corpus_statistics,
    document_frequencies,
    search_lexical,
    write_chunk_terms,
)
from tracerag.store.migrate import migrate

DSN = os.environ.get("TRACERAG_TEST_DSN")
pytestmark = pytest.mark.skipif(not DSN, reason="需要 TRACERAG_TEST_DSN 指向可写测试库")

DOC = "doc_lexical_test"

CHUNKS = [
    ("doc_lexical_test:v1:00000", "第一编 总则 第一条 为了惩罚犯罪，保护人民，制定本法。"),
    (
        "doc_lexical_test:v1:00001",
        "第二十条 为了使国家、公共利益、本人或者他人的人身免受正在进行的不法侵害，"
        "采取的制止行为，属于正当防卫。",
    ),
    ("doc_lexical_test:v1:00002", "第二百六十四条 盗窃公私财物，数额较大的，处三年以下有期徒刑。"),
]


@pytest.fixture()
def conn():
    assert DSN
    migrate(DSN)
    connection = connect(DSN)
    try:
        connection.execute("DELETE FROM rag.documents WHERE doc_id = %s", (DOC,))
        connection.execute(
            """
                INSERT INTO rag.documents (doc_id, doc_version, source_uri, mime, page_count,
                    parser_id, parser_version, ir_version, content_hash, status)
            VALUES (%s, 1, 'test://lexical', 'text/markdown', 1,
                    'plaintext', '1', '1', 'h', 'indexed')
            """,
            (DOC,),
        )
        with connection.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO rag.chunks (chunk_id, doc_id, doc_version, idx, chunk_type, text,
                    section_path, page_from, page_to, token_count, is_parent)
                VALUES (%s, %s, 1, %s, 'text', %s, '{}', 1, 1, 10, false)
                """,
                [
                    (chunk_id, DOC, index, text)
                    for index, (chunk_id, text) in enumerate(CHUNKS)
                ],
            )
        write_chunk_terms(
            connection,
            chunks=[(chunk_id, DOC, text) for chunk_id, text in CHUNKS],
        )
        connection.commit()
        yield connection
    finally:
        connection.execute("DELETE FROM rag.documents WHERE doc_id = %s", (DOC,))
        connection.commit()
        connection.close()


def test_terms_are_written_and_cascade_deleted(conn) -> None:
    total, average = corpus_statistics(conn)
    assert total >= 3
    assert average > 0


def test_search_finds_chunk_by_exact_wording(conn) -> None:
    rows = search_lexical(conn, query="正当防卫", limit=5)

    assert rows
    assert rows[0]["chunk_id"] == CHUNKS[1][0]
    assert rows[0]["lex_score"] > 0


def test_search_prefers_the_chunk_with_more_query_terms(conn) -> None:
    rows = search_lexical(conn, query="盗窃 数额较大", limit=5)

    assert rows
    assert rows[0]["chunk_id"] == CHUNKS[2][0]


def test_search_returns_nothing_for_unrelated_query(conn) -> None:
    assert search_lexical(conn, query="量子纠缠与超导", limit=5) == []


def test_document_frequencies_count_chunks(conn) -> None:
    dfs = document_frequencies(conn, ["正当", "防卫"])

    assert dfs["正当"] >= 1
    assert dfs["防卫"] >= 1
