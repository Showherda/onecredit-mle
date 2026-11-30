-- Applied when the consumer or the service starts. Safe to run more than once.

CREATE EXTENSION IF NOT EXISTS vector;

-- One row per company, holding the latest information received about it.
CREATE TABLE IF NOT EXISTS companies (
    registration_number text PRIMARY KEY,
    -- Status and details are ordered separately, so messages can arrive in any order.
    updated_at          timestamptz NOT NULL,  -- Source time of the newest change of either kind.
    struck_off          boolean NOT NULL DEFAULT false,
    details_updated_at  timestamptz,           -- Source time of the upsert the details below came from.
    -- The details are empty when a company's struck-off event arrives before any upsert.
    name                text,
    nature_of_business  text,
    state               text,
    industry            text,
    -- The text the vectors were computed from. When it changes, they are recomputed.
    embedding_text      text,
    -- One column per model in app/config.py. A column stays empty unless the consumer runs that model.
    embedding_e5_small  vector(384),
    embedding_e5_base   vector(768),
    embedding_bge_m3    vector(1024)
);

-- There is deliberately no vector index: exact search is cheap at this size and never misses a match. See DESIGN.md.

-- Messages that can never be processed, kept for someone to inspect.
CREATE TABLE IF NOT EXISTS rejected_messages (
    message_id  text PRIMARY KEY,  -- Makes a redelivered message a no-op.
    body        bytea NOT NULL,    -- Raw bytes, because a bad message may not be valid text.
    reason      text NOT NULL,
    received_at timestamptz NOT NULL DEFAULT now()
);
