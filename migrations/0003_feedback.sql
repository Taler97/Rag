-- 0003 显式/隐式反馈。

CREATE TABLE IF NOT EXISTS rag.feedback_events (
    id         bigserial PRIMARY KEY,
    request_id uuid REFERENCES rag.request_traces(request_id) ON DELETE CASCADE,
    type       text NOT NULL,
    value      text NOT NULL,
    reason     text,
    comment    text,
    source     text NOT NULL DEFAULT 'api',
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS feedback_request_idx ON rag.feedback_events (request_id);
CREATE INDEX IF NOT EXISTS feedback_created_idx ON rag.feedback_events (created_at DESC);
