-- demo 站配额：按账号日聚合 + 逐次提问明细。
-- 与业务库同库，但只被 demo BFF 读写，不影响 query/eval 链路。

CREATE TABLE IF NOT EXISTS rag.demo_usage_daily (
    user_id    uuid        NOT NULL,
    day        date        NOT NULL,
    asks       integer     NOT NULL DEFAULT 0 CHECK (asks >= 0),
    cost_cny   numeric(10, 6) NOT NULL DEFAULT 0 CHECK (cost_cny >= 0),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, day)
);

CREATE TABLE IF NOT EXISTS rag.demo_asks (
    id         bigserial   PRIMARY KEY,
    user_id    uuid        NOT NULL,
    request_id uuid,
    query      text        NOT NULL,
    verdict    text,
    cost_cny   numeric(10, 6) NOT NULL DEFAULT 0,
    latency_ms integer,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS demo_asks_user_idx ON rag.demo_asks (user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS demo_usage_day_idx ON rag.demo_usage_daily (day);
