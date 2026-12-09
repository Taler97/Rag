-- 引用回查所需的字符偏移（页内偏移，与 ADR-0005 的 locator 同一定义）。
--
-- 只对**单页块**填充：跨页块的 start 在 page_from、end 在 page_to，
-- 单个 (start, end) 无法表达，留 NULL 比给一个错的区间更安全。
-- 旧数据不回填（原始页面文本没有留存，重建后的偏移不可信）。
--
-- 完整的逐块区间仍在 chunks.meta->char_spans 里（含 page 字段），
-- 这两列只是把它提升成可查询、可索引的标量。

ALTER TABLE rag.chunks ADD COLUMN IF NOT EXISTS char_start int;
ALTER TABLE rag.chunks ADD COLUMN IF NOT EXISTS char_end int;

COMMENT ON COLUMN rag.chunks.char_start IS '页内起始字符偏移；跨页块为 NULL';
COMMENT ON COLUMN rag.chunks.char_end   IS '页内结束字符偏移；跨页块为 NULL';
