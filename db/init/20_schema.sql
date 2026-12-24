-- =============================================================================
-- Databox database schema (PostgreSQL + TimescaleDB)
-- Runs once, automatically, the first time the database container starts.
-- =============================================================================

CREATE EXTENSION IF NOT EXISTS timescaledb;

-- ---- Who owns what ----------------------------------------------------------
CREATE TABLE customers (
    id          serial PRIMARY KEY,
    project     text NOT NULL UNIQUE,          -- first topic level, e.g. CME
    name        text,                          -- display name, filled in by you
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE devices (
    id          serial PRIMARY KEY,
    customer_id int  NOT NULL REFERENCES customers(id),
    grp         text NOT NULL,                 -- second topic level, e.g. TU_EVT
    name        text NOT NULL,                 -- third topic level, e.g. MYNAME01
    sn          int,                           -- S/N from the latest frame
    first_seen  timestamptz NOT NULL DEFAULT now(),
    last_seen   timestamptz,
    UNIQUE (customer_id, grp, name)
);

-- What each data-record index means (fill in when the index table is ready)
CREATE TABLE signals (
    idx   integer PRIMARY KEY,
    name  text NOT NULL,
    unit  text
);

-- Per-device signal names & units reported by each box on LISTVARACK
CREATE TABLE device_signals (
    device_id   integer NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
    idx         integer NOT NULL CHECK (idx >= 0 AND idx <= 255),
    name        text NOT NULL,
    unit        text,
    active      boolean NOT NULL DEFAULT true,
    updated_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (device_id, idx)
);

-- Dashboard-only naming/unit preferences (kept separate from telemetry tables)
CREATE SCHEMA IF NOT EXISTS dashboard;

CREATE TABLE dashboard.signal_config (
    device_id    integer NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
    idx          integer NOT NULL CHECK (idx >= 0 AND idx <= 255),
    custom_name  text,
    custom_unit  text,
    name_source  text NOT NULL DEFAULT 'firmware'
                 CHECK (name_source IN ('firmware', 'custom', 'signals')),
    unit_source  text NOT NULL DEFAULT 'firmware'
                 CHECK (unit_source IN ('firmware', 'custom', 'signals')),
    updated_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (device_id, idx)
);

-- ---- Telemetry (TimescaleDB hypertables) ------------------------------------
-- Only the fixed columns are created here. One column per field in
-- ingest/frame_format.py is added by scripts/sync_schema.sh.
CREATE TABLE frames (
    time          timestamptz NOT NULL,        -- device RTC time, or received_at if RTC is bad
    received_at   timestamptz NOT NULL,        -- when the server got the frame
    device_id     int NOT NULL,
    rtc_ok        boolean NOT NULL
);
SELECT create_hypertable('frames', 'time', chunk_time_interval => INTERVAL '1 day');
CREATE INDEX ON frames (device_id, time DESC);

-- idx is created here because compression groups by it. Other record
-- columns (status, value, ...) are added by scripts/sync_schema.sh.
CREATE TABLE readings (
    time       timestamptz NOT NULL,
    device_id  int NOT NULL,
    idx        integer NOT NULL
);
SELECT create_hypertable('readings', 'time', chunk_time_interval => INTERVAL '1 day');
CREATE INDEX ON readings (device_id, idx, time DESC);

-- ACK replies and /ACTION messages (text payloads)
CREATE TABLE events (
    time       timestamptz NOT NULL DEFAULT now(),
    device_id  int,                            -- NULL for root-level /ACTION
    topic      text NOT NULL,
    msg_type   text NOT NULL,
    payload    text
);
SELECT create_hypertable('events', 'time', chunk_time_interval => INTERVAL '7 days');
CREATE INDEX ON events (device_id, time DESC);

-- Frames that failed to decode, kept for troubleshooting
CREATE TABLE bad_frames (
    received_at  timestamptz NOT NULL DEFAULT now(),
    topic        text NOT NULL,
    reason       text NOT NULL,
    payload      bytea
);

-- ---- Compression and retention ---------------------------------------------
ALTER TABLE frames SET (
    timescaledb.compress,
    timescaledb.compress_segmentby = 'device_id',
    timescaledb.compress_orderby   = 'time DESC'
);
SELECT add_compression_policy('frames', INTERVAL '7 days');

ALTER TABLE readings SET (
    timescaledb.compress,
    timescaledb.compress_segmentby = 'device_id, idx',
    timescaledb.compress_orderby   = 'time DESC'
);
SELECT add_compression_policy('readings', INTERVAL '7 days');

-- Uncomment to delete old data automatically:
-- SELECT add_retention_policy('readings', INTERVAL '2 years');
-- SELECT add_retention_policy('frames',   INTERVAL '2 years');

-- ---- Permissions for the ingest service -------------------------------------
GRANT SELECT, INSERT, UPDATE ON customers, devices TO ingest;
GRANT SELECT, INSERT ON frames, readings, events, bad_frames TO ingest;
GRANT SELECT ON signals TO ingest;
GRANT USAGE ON SEQUENCE customers_id_seq, devices_id_seq TO ingest;
GRANT SELECT, INSERT, UPDATE ON device_signals TO ingest;
GRANT USAGE ON SCHEMA dashboard TO ingest;
GRANT SELECT ON dashboard.signal_config TO ingest;

-- ---- Per-customer read-only access for Grafana ------------------------------
-- Each customer gets a login role (e.g. cme_reader) that can only see its own
-- schema (e.g. cust_cme). That schema holds views filtered to the customer's
-- devices. Customers cannot see the real tables and cannot change anything.

-- (Re)build one customer's views. Called by add_customer_reader and by
-- scripts/sync_schema.sh after the frame format changes.
CREATE OR REPLACE FUNCTION refresh_customer_views(p_project text)
RETURNS void
LANGUAGE plpgsql
AS $$
DECLARE
    cid  int;
    r    text := lower(p_project) || '_reader';
    s    text := 'cust_' || lower(p_project);
BEGIN
    SELECT id INTO cid FROM customers WHERE project = p_project;
    IF cid IS NULL OR NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
        RETURN;                                -- customer has no reader login yet
    END IF;

    EXECUTE format('CREATE SCHEMA IF NOT EXISTS %I', s);

    -- Drop and recreate, because the column list may have changed
    EXECUTE format(
        'DROP VIEW IF EXISTS %I.devices, %I.frames, %I.readings, %I.events, %I.device_signals',
        s, s, s, s, s
    );

    EXECUTE format($v$
        CREATE VIEW %I.devices WITH (security_barrier) AS
        SELECT id, grp, name, sn, first_seen, last_seen
        FROM public.devices
        WHERE customer_id = %s
    $v$, s, cid);

    EXECUTE format($v$
        CREATE VIEW %I.frames WITH (security_barrier) AS
        SELECT d.grp, d.name AS device, f.*
        FROM public.frames f
        JOIN public.devices d ON d.id = f.device_id
        WHERE d.customer_id = %s
    $v$, s, cid);

    EXECUTE format($v$
        CREATE VIEW %I.readings WITH (security_barrier) AS
        SELECT
            d.grp,
            d.name AS device,
            CASE cfg.name_source
                WHEN 'custom'   THEN COALESCE(cfg.custom_name, 'var' || r.idx::text)
                WHEN 'signals'  THEN COALESCE(sg.name, 'var' || r.idx::text)
                WHEN 'firmware' THEN COALESCE(ds.name, 'var' || r.idx::text)
                ELSE                 COALESCE(ds.name, sg.name, 'var' || r.idx::text)
            END AS signal,
            CASE cfg.unit_source
                WHEN 'custom'   THEN cfg.custom_unit
                WHEN 'signals'  THEN sg.unit
                WHEN 'firmware' THEN ds.unit
                ELSE                 COALESCE(ds.unit, sg.unit)
            END AS unit,
            r.*,
            COALESCE(ds.active, true) AS active
        FROM public.readings r
        JOIN public.devices d ON d.id = r.device_id
        LEFT JOIN public.device_signals ds
               ON ds.device_id = r.device_id AND ds.idx = r.idx
        LEFT JOIN public.signals sg
               ON sg.idx = r.idx
        LEFT JOIN dashboard.signal_config cfg
               ON cfg.device_id = r.device_id AND cfg.idx = r.idx
        WHERE d.customer_id = %s
    $v$, s, cid);

    EXECUTE format($v$
        CREATE VIEW %I.device_signals WITH (security_barrier) AS
        SELECT
            d.grp,
            d.name AS device,
            d.id AS device_id,
            COALESCE(ds.idx, cfg.idx) AS idx,
            'var' || COALESCE(ds.idx, cfg.idx)::text AS var_key,
            ds.name AS firmware_name,
            ds.unit AS firmware_unit,
            sg.name AS signals_name,
            sg.unit AS signals_unit,
            cfg.custom_name,
            cfg.custom_unit,
            COALESCE(cfg.name_source, CASE WHEN ds.name IS NOT NULL THEN 'firmware' ELSE 'signals' END) AS name_source,
            COALESCE(cfg.unit_source, CASE WHEN ds.unit IS NOT NULL THEN 'firmware' ELSE 'signals' END) AS unit_source,
            CASE cfg.name_source
                WHEN 'custom'   THEN COALESCE(cfg.custom_name, 'var' || COALESCE(ds.idx, cfg.idx)::text)
                WHEN 'signals'  THEN COALESCE(sg.name, 'var' || COALESCE(ds.idx, cfg.idx)::text)
                WHEN 'firmware' THEN COALESCE(ds.name, 'var' || COALESCE(ds.idx, cfg.idx)::text)
                ELSE                 COALESCE(ds.name, sg.name, 'var' || COALESCE(ds.idx, cfg.idx)::text)
            END AS signal,
            CASE cfg.unit_source
                WHEN 'custom'   THEN cfg.custom_unit
                WHEN 'signals'  THEN sg.unit
                WHEN 'firmware' THEN ds.unit
                ELSE                 COALESCE(ds.unit, sg.unit)
            END AS unit,
            COALESCE(ds.active, true) AS active,
            GREATEST(ds.updated_at, cfg.updated_at) AS updated_at
        FROM public.device_signals ds
        FULL OUTER JOIN dashboard.signal_config cfg
                     ON cfg.device_id = ds.device_id AND cfg.idx = ds.idx
        JOIN public.devices d
          ON d.id = COALESCE(ds.device_id, cfg.device_id)
        LEFT JOIN public.signals sg
               ON sg.idx = COALESCE(ds.idx, cfg.idx)
        WHERE d.customer_id = %s
    $v$, s, cid);

    EXECUTE format($v$
        CREATE VIEW %I.events WITH (security_barrier) AS
        SELECT e.time, d.grp, d.name AS device, e.device_id, e.msg_type, e.payload
        FROM public.events e
        JOIN public.devices d ON d.id = e.device_id
        WHERE d.customer_id = %s
    $v$, s, cid);

    EXECUTE format('GRANT USAGE ON SCHEMA %I TO %I', s, r);
    EXECUTE format('GRANT SELECT ON ALL TABLES IN SCHEMA %I TO %I', s, r);
END
$$;

-- Create (or reset the password of) a customer's read-only login.
-- Usage (as postgres):  SELECT add_customer_reader('CME', 'a-strong-password');
CREATE FUNCTION add_customer_reader(p_project text, p_password text)
RETURNS text
LANGUAGE plpgsql
AS $$
DECLARE
    r    text := lower(p_project) || '_reader';
    s    text := 'cust_' || lower(p_project);
BEGIN
    INSERT INTO customers (project) VALUES (p_project) ON CONFLICT (project) DO NOTHING;

    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
        EXECUTE format('ALTER ROLE %I WITH LOGIN PASSWORD %L', r, p_password);
    ELSE
        EXECUTE format('CREATE ROLE %I WITH LOGIN PASSWORD %L', r, p_password);
    END IF;
    EXECUTE format('ALTER ROLE %I SET search_path = %I, public', r, s);
    EXECUTE format('ALTER ROLE %I SET statement_timeout = %L', r, '30s');
    EXECUTE format('ALTER ROLE %I CONNECTION LIMIT 10', r);

    PERFORM refresh_customer_views(p_project);
    RETURN r;
END
$$;

REVOKE EXECUTE ON FUNCTION refresh_customer_views(text) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION add_customer_reader(text, text) FROM PUBLIC;
