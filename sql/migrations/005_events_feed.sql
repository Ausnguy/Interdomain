-- The events the detector publishes, the feed log clients can resume from,
-- reference data for lookups, and API keys.
--
-- Supersedes the per-batch origin tracking of 004. Its tables are left in
-- place, unused, so nothing already stored is lost.

CREATE TABLE events (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('visibility_loss', 'origin_change', 'flapping')),
    severity SMALLINT NOT NULL CHECK (severity BETWEEN 1 AND 3),
    is_open BOOLEAN NOT NULL,
    asn BIGINT NOT NULL,
    other_asn BIGINT,
    country TEXT,
    started_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    ended_at TIMESTAMPTZ,
    -- Every prefix touched. The body lists only the first 50.
    prefixes CIDR[] NOT NULL,
    body JSONB NOT NULL,
    -- When each vantage point saw it, by collector. Only served one event at
    -- a time, because it is larger than everything else together.
    spread JSONB
);

CREATE INDEX idx_events_started ON events (started_at DESC, id DESC);
CREATE INDEX idx_events_asn ON events (asn, started_at DESC);
CREATE INDEX idx_events_other_asn ON events (other_asn, started_at DESC) WHERE other_asn IS NOT NULL;
CREATE INDEX idx_events_open ON events (is_open) WHERE is_open;
CREATE INDEX idx_events_prefixes ON events USING GIN (prefixes);

-- One row per message on the feed. seq is what clients resume from.
CREATE TABLE event_log (
    seq BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_id TEXT NOT NULL REFERENCES events (id) ON DELETE CASCADE,
    change TEXT NOT NULL CHECK (change IN ('opened', 'updated', 'closed')),
    logged_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    body JSONB NOT NULL
);

CREATE INDEX idx_event_log_event ON event_log (event_id, seq);
CREATE INDEX idx_event_log_logged ON event_log (logged_at);

CREATE TABLE networks (
    asn BIGINT PRIMARY KEY,
    name TEXT NOT NULL,
    handle TEXT,
    country TEXT,
    prefixes INT NOT NULL DEFAULT 0
);

CREATE INDEX idx_networks_name ON networks (lower(name) text_pattern_ops);

-- Who normally announces what, from RIPE's RIS whois dump.
CREATE TABLE routes (
    prefix CIDR NOT NULL,
    origin_asn BIGINT NOT NULL,
    peers INT NOT NULL
);

CREATE INDEX idx_routes_prefix ON routes USING GIST (prefix inet_ops);
CREATE INDEX idx_routes_origin ON routes (origin_asn);

CREATE TABLE detector_state (
    only_row BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (only_row),
    -- When this site first started watching. Never changes, so pages can say
    -- how far back "nothing happened" reaches.
    recording_since TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    started_at TIMESTAMPTZ NOT NULL,
    heartbeat_at TIMESTAMPTZ NOT NULL,
    last_message_at TIMESTAMPTZ,
    warming_up BOOLEAN NOT NULL,
    reference_at TIMESTAMPTZ,
    peers INT NOT NULL DEFAULT 0
);

CREATE TABLE api_keys (
    id TEXT PRIMARY KEY,
    -- SHA-256 of a 256-bit random secret. The secret itself is never stored.
    secret_hash BYTEA NOT NULL,
    label TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_used_on DATE,
    revoked_at TIMESTAMPTZ
);
