-- 历史提问：保存回答卡片所需的完整响应，刷新/重登后直接回放，不重新调用模型。
-- demo_asks 只在跑过 0007 的库里存在，其它库跳过，避免 migrate 失败。
DO $$
BEGIN
    IF to_regclass('rag.demo_asks') IS NOT NULL THEN
        ALTER TABLE rag.demo_asks ADD COLUMN IF NOT EXISTS payload jsonb;
        ALTER TABLE rag.demo_asks ADD COLUMN IF NOT EXISTS doc_ids jsonb;
    END IF;
END $$;
