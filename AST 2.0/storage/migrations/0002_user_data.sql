-- Everything that belongs to a user. Every table carries user_id, and every link between two of them includes it, so a row
-- can never point at another user's row. Large content is a file; its path must lie in that user's folder.

CREATE TABLE datasets (
    id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id            uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    name               text NOT NULL CHECK (length(name) BETWEEN 1 AND 200),
    file_sha256        text NOT NULL CHECK (length(file_sha256) = 64),
    bytes              bigint NOT NULL CHECK (bytes >= 0),
    source             text NOT NULL CHECK (source IN ('upload', 'drive', 'mysql', 'postgres', 'document_table', 'join')),
    current_version_id uuid,
    origin_result_id   uuid,
    created_at         timestamptz NOT NULL DEFAULT now(),
    UNIQUE (id, user_id),
    UNIQUE (user_id, file_sha256, name)
);
CREATE INDEX datasets_by_user ON datasets (user_id, created_at DESC);

CREATE TABLE dataset_versions (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    dataset_id        uuid NOT NULL,
    user_id           uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    version_no        integer NOT NULL CHECK (version_no > 0),
    parent_version_id uuid,
    kind              text NOT NULL CHECK (length(kind) BETWEEN 1 AND 40),
    content_sha256    text NOT NULL CHECK (length(content_sha256) = 64),
    row_count         bigint,
    col_count         integer,
    file_path         text NOT NULL CHECK (starts_with(file_path, 'users/' || user_id || '/') AND position('..' IN file_path) = 0),
    note              text NOT NULL DEFAULT '' CHECK (length(note) <= 500),
    created_at        timestamptz NOT NULL DEFAULT now(),
    UNIQUE (dataset_id, version_no),
    UNIQUE (id, dataset_id, user_id),
    FOREIGN KEY (dataset_id, user_id) REFERENCES datasets (id, user_id) ON DELETE CASCADE,
    FOREIGN KEY (parent_version_id, dataset_id, user_id) REFERENCES dataset_versions (id, dataset_id, user_id)
);
CREATE INDEX dataset_versions_user ON dataset_versions (user_id);
ALTER TABLE datasets ADD FOREIGN KEY (current_version_id, id, user_id)
    REFERENCES dataset_versions (id, dataset_id, user_id) DEFERRABLE INITIALLY DEFERRED;

CREATE TABLE documents (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id     uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    name        text NOT NULL CHECK (length(name) BETWEEN 1 AND 200),
    file_sha256 text NOT NULL CHECK (length(file_sha256) = 64),
    file_type   text NOT NULL CHECK (length(file_type) <= 10),
    status      text NOT NULL CHECK (status IN ('indexing', 'ready', 'failed')),
    chunk_count integer,
    pii_report  json,
    tables      json,
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (id, user_id),
    UNIQUE (user_id, file_sha256, file_type)
);

CREATE TABLE history (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id     uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    kind        text NOT NULL CHECK (kind IN ('question', 'follow_up', 'document_question', 'document_insights')),
    dataset_id  uuid,
    version_id  uuid,
    document_id uuid,
    question    text NOT NULL,
    response    bytea NOT NULL,                        -- gzip-compressed JSON: the answer as it was shown
    created_at  timestamptz NOT NULL DEFAULT now(),
    CHECK ((dataset_id IS NULL) <> (document_id IS NULL)),
    CHECK (version_id IS NULL OR dataset_id IS NOT NULL),
    FOREIGN KEY (dataset_id, user_id) REFERENCES datasets (id, user_id) ON DELETE CASCADE,
    FOREIGN KEY (version_id, dataset_id, user_id) REFERENCES dataset_versions (id, dataset_id, user_id) ON DELETE CASCADE,
    FOREIGN KEY (document_id, user_id) REFERENCES documents (id, user_id) ON DELETE CASCADE
);
CREATE INDEX history_by_user ON history (user_id, created_at DESC);
CREATE INDEX history_dataset ON history (dataset_id);
CREATE INDEX history_document ON history (document_id);

CREATE TABLE results (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id     uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    kind        text NOT NULL CHECK (kind IN ('auto_analyze', 'join')),
    title       text NOT NULL DEFAULT '',
    response    bytea NOT NULL,
    file_path   text CHECK (starts_with(file_path, 'users/' || user_id || '/') AND position('..' IN file_path) = 0),
    redo_counts json NOT NULL DEFAULT '{}',
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (id, user_id)
);
CREATE INDEX results_by_user ON results (user_id, kind, created_at DESC);
ALTER TABLE datasets ADD FOREIGN KEY (origin_result_id, user_id)
    REFERENCES results (id, user_id) ON DELETE SET NULL (origin_result_id);

-- Which datasets a result was made from: deleting one of them deletes the result.
CREATE TABLE result_sources (
    result_id  uuid NOT NULL,
    dataset_id uuid NOT NULL,
    version_id uuid,
    user_id    uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    PRIMARY KEY (result_id, dataset_id),
    FOREIGN KEY (result_id, user_id) REFERENCES results (id, user_id) ON DELETE CASCADE,
    FOREIGN KEY (dataset_id, user_id) REFERENCES datasets (id, user_id) ON DELETE CASCADE,
    FOREIGN KEY (version_id, dataset_id, user_id) REFERENCES dataset_versions (id, dataset_id, user_id) ON DELETE CASCADE
);
CREATE INDEX result_sources_dataset ON result_sources (dataset_id);

CREATE TABLE usage_daily (
    user_id uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    day     date NOT NULL,
    calls   integer NOT NULL DEFAULT 0 CHECK (calls >= 0),
    PRIMARY KEY (user_id, day)
);

-- The hash of an entry covers its body and the hash OF its detail, so the detail can be erased and the chain still holds.
CREATE TABLE audit_entries (
    seq           bigint PRIMARY KEY,
    created_at    timestamptz NOT NULL,
    actor         uuid,                                -- users.audit_actor, with no link once the user is gone
    dataset_id    uuid,
    body          text NOT NULL,
    detail        text,
    detail_salt   bytea,
    detail_sha256 text,
    prev          text NOT NULL,
    hash          text NOT NULL
);
CREATE INDEX audit_entries_actor ON audit_entries (actor, seq DESC);
CREATE INDEX audit_entries_dataset ON audit_entries (dataset_id);

-- Files and folders whose rows are gone and which still have to be removed from disk.
CREATE TABLE erasures (
    path       text PRIMARY KEY CHECK (starts_with(path, 'users/') AND position('..' IN path) = 0),
    started_at timestamptz NOT NULL DEFAULT now()
);
