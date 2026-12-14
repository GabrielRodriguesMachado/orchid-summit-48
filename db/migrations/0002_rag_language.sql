ALTER TABLE rag_chunks DROP COLUMN lexemes;
ALTER TABLE rag_chunks ADD COLUMN config regconfig NOT NULL DEFAULT 'portuguese';
ALTER TABLE rag_chunks ADD COLUMN lexemes tsvector GENERATED ALWAYS AS (to_tsvector(config, content)) STORED;
