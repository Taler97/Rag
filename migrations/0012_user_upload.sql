-- 用户上传：文档属主 + 每日上传配额计数。
--
-- 公共语料库与用户上传库是两个独立的 PG 库（同一个 rag schema）；
-- 公共库里的 owner_id 保持 NULL，用户库里的行都带 owner_id。
-- 检索按库分开查，所以这里只需要能标出属主，不需要跨库外键。

ALTER TABLE rag.documents ADD COLUMN IF NOT EXISTS owner_id text;

CREATE INDEX IF NOT EXISTS documents_owner_idx ON rag.documents (owner_id)
    WHERE owner_id IS NOT NULL;

-- 每人每天可入库的文档数（demo 配额，与每日提问次数同一张表）。
ALTER TABLE rag.demo_usage_daily ADD COLUMN IF NOT EXISTS docs int NOT NULL DEFAULT 0;
