-- NLI claim-level support snapshot; nullable so old rows remain valid.
ALTER TABLE rag.request_traces ADD COLUMN IF NOT EXISTS support jsonb;
