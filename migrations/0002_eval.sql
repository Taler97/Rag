-- 0002 评测、归因、参数注册表、配置版本与实验记录。

CREATE TABLE IF NOT EXISTS rag.judge_runs (
    id          bigserial PRIMARY KEY,
    request_id  uuid REFERENCES rag.request_traces(request_id) ON DELETE CASCADE,
    judge_type  text NOT NULL,
    model       text NOT NULL,
    input_hash  char(64),
    output      jsonb NOT NULL DEFAULT '{}',
    confidence  numeric(5, 4),
    cost_cny    numeric(10, 6) NOT NULL DEFAULT 0,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS rag.failure_cases (
    id               bigserial PRIMARY KEY,
    request_id       uuid REFERENCES rag.request_traces(request_id) ON DELETE CASCADE,
    stage            text NOT NULL,
    subtype          text NOT NULL,
    confidence       numeric(5, 4),
    evidence         jsonb NOT NULL DEFAULT '{}',
    suggested_action text,
    human_label      text,
    human_note       text,
    created_at       timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS rag.eval_datasets (
    id         text PRIMARY KEY,
    name       text NOT NULL,
    version    int  NOT NULL DEFAULT 1,
    split      text NOT NULL DEFAULT 'dev',
    frozen     boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS rag.eval_queries (
    dataset_id   text NOT NULL REFERENCES rag.eval_datasets(id) ON DELETE CASCADE,
    id           text NOT NULL,
    level        text NOT NULL DEFAULT 'l1',
    query        text NOT NULL,
    language     text,
    answerability text,
    split        text NOT NULL DEFAULT 'dev',
    created_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (dataset_id, id)
);

CREATE TABLE IF NOT EXISTS rag.eval_qrels (
    dataset_id      text NOT NULL,
    query_id        text NOT NULL,
    doc_content_hash char(64) NOT NULL,
    page            int NOT NULL,
    char_start      int NOT NULL,
    char_end        int NOT NULL,
    grade           smallint NOT NULL DEFAULT 1,
    PRIMARY KEY (dataset_id, query_id, doc_content_hash, page, char_start, char_end),
    FOREIGN KEY (dataset_id, query_id) REFERENCES rag.eval_queries(dataset_id, id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS rag.eval_runs (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    dataset_id     text,
    config_version text,
    index_version  text,
    metrics        jsonb NOT NULL DEFAULT '{}',
    report_path    text,
    created_at     timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS rag.param_registry (
    param         text PRIMARY KEY,
    tier          text NOT NULL,
    current_value numeric,
    min_value     numeric,
    max_value     numeric,
    step          numeric,
    unit          text,
    trigger       jsonb NOT NULL DEFAULT '{}',
    guardrails    jsonb NOT NULL DEFAULT '{}',
    updated_at    timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT param_tier_check CHECK (tier IN ('hot', 'warm', 'cold'))
);

CREATE TABLE IF NOT EXISTS rag.config_versions (
    version        text PRIMARY KEY,
    config         jsonb NOT NULL,
    parent_version text,
    status         text NOT NULL DEFAULT 'draft',
    created_by     text NOT NULL DEFAULT 'human',
    created_at     timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT config_status_check CHECK (status IN ('draft', 'canary', 'active', 'retired', 'rolled_back'))
);

CREATE TABLE IF NOT EXISTS rag.experiments (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    hypothesis      text,
    param           text NOT NULL,
    from_value      numeric,
    to_value        numeric,
    config_version  text,
    offline_metrics jsonb NOT NULL DEFAULT '{}',
    canary_metrics  jsonb NOT NULL DEFAULT '{}',
    decision        text NOT NULL DEFAULT 'running',
    rollback_version text,
    started_at      timestamptz NOT NULL DEFAULT now(),
    ended_at        timestamptz,
    CONSTRAINT experiment_decision_check CHECK (decision IN ('running', 'promoted', 'rolled_back', 'inconclusive'))
);

CREATE INDEX IF NOT EXISTS failure_cases_stage_idx ON rag.failure_cases (stage, subtype, created_at DESC);
CREATE INDEX IF NOT EXISTS judge_runs_request_idx ON rag.judge_runs (request_id);
CREATE INDEX IF NOT EXISTS experiments_param_idx ON rag.experiments (param, started_at DESC);
CREATE INDEX IF NOT EXISTS eval_queries_dataset_idx ON rag.eval_queries (dataset_id, level, split);
