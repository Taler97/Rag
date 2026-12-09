-- 文档展示名：给人看的标题，doc_id 仍然作为索引与引用键。
ALTER TABLE rag.documents ADD COLUMN IF NOT EXISTS title text;
