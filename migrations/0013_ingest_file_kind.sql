-- 用户上传任务：job_runs.kind 允许 ingest_file。
--
-- 0001 的 CHECK 只列了 ingest/eval/autopilot；上传链路入队的是 ingest_file，
-- 不加这一条会在 enqueue 时抛 CheckViolation，接口直接 500。

ALTER TABLE rag.job_runs DROP CONSTRAINT IF EXISTS job_runs_kind_check;

ALTER TABLE rag.job_runs ADD CONSTRAINT job_runs_kind_check
    CHECK (kind IN ('ingest', 'ingest_file', 'eval', 'autopilot'));
