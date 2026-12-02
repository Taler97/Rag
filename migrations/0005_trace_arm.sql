-- 0005 canary arm 标记：trace 记录控制/实验组，供 shadow / 护栏 / 回滚使用。

ALTER TABLE rag.request_traces ADD COLUMN IF NOT EXISTS arm text NOT NULL DEFAULT 'control';
ALTER TABLE rag.request_traces ADD COLUMN IF NOT EXISTS experiment_id text;

CREATE INDEX IF NOT EXISTS traces_arm_created_idx
    ON rag.request_traces (arm, created_at DESC);

CREATE INDEX IF NOT EXISTS traces_experiment_idx
    ON rag.request_traces (experiment_id, created_at DESC);
