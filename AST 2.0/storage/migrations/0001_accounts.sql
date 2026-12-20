-- Accounts: who a user is, which sign-ins belong to them, and which sessions are open.
-- These are read before the user is known, so they have no row rule. Only the auth package may use them.

CREATE TABLE users (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    email            text NOT NULL CHECK (email = lower(email) AND position('@' IN email) > 1 AND length(email) <= 320),
    display_name     text NOT NULL DEFAULT '' CHECK (length(display_name) <= 200),
    audit_actor      uuid NOT NULL UNIQUE DEFAULT gen_random_uuid(),   -- the only name audit entries use for this person
    is_admin         boolean NOT NULL DEFAULT false,
    daily_call_limit integer CHECK (daily_call_limit >= 0),            -- NULL: the app's default
    erasing          boolean NOT NULL DEFAULT false,
    created_at       timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX users_email ON users (lower(email));

CREATE TABLE identities (
    provider            text NOT NULL CHECK (provider IN ('google', 'github')),
    provider_account_id text NOT NULL CHECK (length(provider_account_id) BETWEEN 1 AND 255),
    user_id             uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    email               text,                          -- the address shown for this sign-in
    verified_emails     text[] NOT NULL DEFAULT '{}',  -- every address the provider had verified at the last sign-in
    linked_at           timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (provider, provider_account_id)
);
CREATE INDEX identities_user ON identities (user_id);
CREATE INDEX identities_verified_emails ON identities USING gin (verified_emails);

CREATE TABLE sessions (
    id_hash    text PRIMARY KEY CHECK (length(id_hash) = 64),          -- SHA-256: the id itself is never stored
    user_id    uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    provider   text NOT NULL,
    created_at timestamptz NOT NULL,
    last_seen  timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    ended_at   timestamptz
);
CREATE INDEX sessions_user ON sessions (user_id);
