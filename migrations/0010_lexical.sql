-- BM25 词法召回：每个子块的词频 + GIN 索引。
--
-- 存词频而不是 tsvector：中文需要二元组分词，Postgres 内置分词器做不了，
-- 而 zhparser 是扩展、装不了就不可用。这里用 jsonb 存 {词项: 频次}，
-- 查询用 `terms ?| %s` 走 jsonb_path_ops 的 GIN 索引取候选，
-- 打分在进程内按标准 BM25 完成（见 tracerag.retrieval.lexical）。
--
-- 只影响子块：父块不参与检索（与 dense 通道一致）。

CREATE TABLE IF NOT EXISTS rag.chunk_terms (
    chunk_id varchar(120) PRIMARY KEY REFERENCES rag.chunks(chunk_id) ON DELETE CASCADE,
    doc_id   varchar(64)  NOT NULL,
    -- 词项总数，BM25 的长度归一化用；不是字符数。
    length   int          NOT NULL,
    terms    jsonb        NOT NULL
);

CREATE INDEX IF NOT EXISTS chunk_terms_terms_gin
    ON rag.chunk_terms USING gin (terms jsonb_path_ops);

CREATE INDEX IF NOT EXISTS chunk_terms_doc_idx
    ON rag.chunk_terms (doc_id);
