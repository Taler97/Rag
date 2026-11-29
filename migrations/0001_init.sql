-- 0001 核心表：文档、父子块、向量空间、索引版本、任务、请求 trace。
-- 目标库：rag。旧库为空时允许删除旧表；非空时直接报错，避免误删。

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE SCHEMA IF NOT EXISTS rag;

DO $$
BEGIN
    IF to_regclass('rag.documents') IS NOT NULL THEN
        IF (SELECT count(*) FROM rag.documents) = 0 THEN
            DROP VIEW IF EXISTS rag.chunks_active CASCADE;
            DROP TABLE IF EXISTS rag.chunk_embeddings CASCADE;
            DROP TABLE IF EXISTS rag.chunks CASCADE;
            DROP TABLE IF EXISTS rag.documents CASCADE;
            DROP TABLE IF EXISTS rag.embedding_specs CASCADE;
            DROP TABLE IF EXISTS rag.active_spec CASCADE;
        ELSE
            RAISE EXCEPTION 'rag.documents 非空，拒绝自动重建；请先备份并手动迁移';
        END IF;
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS rag.documents (
    doc_id              varchar(64) PRIMARY KEY,
    doc_version         int         NOT NULL DEFAULT 1,
    source_uri          text        NOT NULL,
    source_original_uri text,
    mime                text        NOT NULL,
    page_count          int         NOT NULL DEFAULT 0,
    parser_id           text        NOT NULL,
    parser_version      text        NOT NULL,
    ir_version          text        NOT NULL,
    content_hash        char(64)    NOT NULL,
    status              text        NOT NULL DEFAULT 'pending',
    error               text,
    created_at          timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS rag.chunks (
    chunk_id        varchar(120) PRIMARY KEY,
    doc_id          varchar(64)  NOT NULL REFERENCES rag.documents(doc_id) ON DELETE CASCADE,
    doc_version     int          NOT NULL,
    idx             int          NOT NULL,
    chunk_type      varchar(16)  NOT NULL,
    text            text         NOT NULL,
    section_path    text[]       NOT NULL DEFAULT '{}',
    page_from       int          NOT NULL,
    page_to         int          NOT NULL,
    token_count     int          NOT NULL,
    is_parent       boolean      NOT NULL DEFAULT false,
    parent_id       varchar(120),
    meta            jsonb        NOT NULL DEFAULT '{}',
    chunker_version text         NOT NULL DEFAULT 'structure-v1',
    chunk_params    jsonb        NOT NULL DEFAULT '{}',
    created_at      timestamptz  NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS rag.embedding_specs (
    spec_id    text PRIMARY KEY,
    spec       jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS rag.active_spec (
    only_row boolean PRIMARY KEY DEFAULT true CHECK (only_row),
    spec_id  text NOT NULL
);

CREATE TABLE IF NOT EXISTS rag.chunk_embeddings (
    chunk_id   varchar(120) NOT NULL REFERENCES rag.chunks(chunk_id) ON DELETE CASCADE,
    spec_id    text         NOT NULL,
    embedding  vector(1024) NOT NULL,
    created_at timestamptz  NOT NULL DEFAULT now(),
    PRIMARY KEY (chunk_id, spec_id)
);

CREATE TABLE IF NOT EXISTS rag.index_versions (
    index_version   text PRIMARY KEY,
    spec_id         text NOT NULL,
    chunker_version text NOT NULL,
    parser_version  text NOT NULL,
    kind            text NOT NULL,
    status          text NOT NULL,
    built_at        timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS rag.job_runs (
    id            bigserial PRIMARY KEY,
    kind          text        NOT NULL,
    payload       jsonb       NOT NULL DEFAULT '{}',
    state         text        NOT NULL DEFAULT 'pending',
    attempts      int         NOT NULL DEFAULT 0,
    max_attempts  int         NOT NULL DEFAULT 3,
    run_after     timestamptz NOT NULL DEFAULT now(),
    locked_at     timestamptz,
    error         text,
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT job_runs_kind_check  CHECK (kind IN ('ingest', 'eval', 'autopilot')),
    CONSTRAINT job_runs_state_check CHECK (state IN ('pending', 'running', 'done', 'failed', 'dead'))
);

CREATE TABLE IF NOT EXISTS rag.request_traces (
    request_id     uuid PRIMARY KEY,
    session_id     text,
    query          text        NOT NULL,
    config_version text        NOT NULL,
    index_version  text        NOT NULL,
    candidates     jsonb       NOT NULL DEFAULT '[]',
    gate           jsonb,
    context        jsonb       NOT NULL DEFAULT '[]',
    answer         text,
    citations      jsonb       NOT NULL DEFAULT '[]',
    latency_ms     jsonb       NOT NULL DEFAULT '{}',
    cost_cny       numeric(10, 6) NOT NULL DEFAULT 0,
    created_at     timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS chunks_doc_idx ON rag.chunks (doc_id, doc_version);
CREATE INDEX IF NOT EXISTS chunks_trgm_idx ON rag.chunks USING gin (text gin_trgm_ops);
CREATE INDEX IF NOT EXISTS chunk_emb_v1_idx ON rag.chunk_embeddings
    USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 200);
CREATE INDEX IF NOT EXISTS job_runs_queue_idx ON rag.job_runs (state, run_after, created_at);
CREATE INDEX IF NOT EXISTS job_runs_kind_idx ON rag.job_runs (kind, created_at DESC);
CREATE INDEX IF NOT EXISTS traces_created_idx ON rag.request_traces (created_at DESC);
CREATE INDEX IF NOT EXISTS index_versions_status_idx ON rag.index_versions (status, built_at DESC);
