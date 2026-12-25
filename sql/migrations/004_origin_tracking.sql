-- Origin tracking for hijack detection.
--
-- bgp_prefix_origins remembers which AS originates each prefix and when it
-- was first and last seen. bgp_alerts records each time a prefix with an
-- established origin is announced by a new one (see processing/origins.py).

CREATE TABLE IF NOT EXISTS bgp_prefix_origins (
    prefix CIDR NOT NULL,
    origin_asn BIGINT NOT NULL,
    first_seen TIMESTAMPTZ NOT NULL,
    last_seen TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (prefix, origin_asn)
);

-- Retention deletes by last_seen.
CREATE INDEX IF NOT EXISTS idx_bgp_prefix_origins_last_seen
    ON bgp_prefix_origins (last_seen);


CREATE TABLE IF NOT EXISTS bgp_alerts (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    detected_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    observed_at TIMESTAMPTZ NOT NULL,

    kind TEXT NOT NULL CHECK (kind IN ('moas', 'origin_change')),
    prefix CIDR NOT NULL,
    new_origin BIGINT NOT NULL,
    known_origins BIGINT[] NOT NULL,

    -- The announcement that triggered the alert. Raw events expire after a
    -- couple of hours, so the evidence is kept here.
    collector TEXT,
    peer_asn BIGINT,
    as_path BIGINT[]
);

CREATE INDEX IF NOT EXISTS idx_bgp_alerts_detected_at
    ON bgp_alerts (detected_at DESC);
