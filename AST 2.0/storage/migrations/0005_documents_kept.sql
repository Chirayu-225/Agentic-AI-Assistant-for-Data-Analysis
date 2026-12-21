-- Documents are kept (step 9): a row is also the record of its indexing job. A job that was running when the backend
-- stopped is marked 'interrupted' at the next start. indexed_at changes only when the index is built again, so a saved
-- answer can tell that it came from an earlier index.
ALTER TABLE documents DROP CONSTRAINT documents_status_check;
ALTER TABLE documents ADD CONSTRAINT documents_status_check CHECK (status IN ('indexing', 'ready', 'failed', 'interrupted'));
ALTER TABLE documents
    ADD COLUMN started_at timestamptz,
    ADD COLUMN indexed_at timestamptz,
    ADD COLUMN word_count integer,
    ADD COLUMN char_count integer,
    ADD COLUMN error      text CHECK (length(error) <= 500);

GRANT UPDATE (started_at, indexed_at, word_count, char_count, error) ON documents TO ast_app;
