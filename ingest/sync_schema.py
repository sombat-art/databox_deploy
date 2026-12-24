"""Bring the database in line with frame_format.py and signal metadata tables.

Run it with scripts/sync_schema.sh (it needs the database admin password).
It is safe to run any number of times.

What it does:
  1. Adds a column to frames/readings for every new field in frame_format.py
  2. Warns about columns whose type changed, or that are no longer in the format
     (it never deletes or changes existing columns: your old data stays)
  3. Ensures public.device_signals, dashboard.signal_config, grants, and
     refresh_customer_views() are up to date
  4. Rebuilds every customer's views so customers can see the latest columns & signals
"""
import os
import sys

import psycopg

from decoder import HEADER_COLUMNS, RECORD_COLUMNS

FIXED_COLUMNS = {
    "frames": {"time", "received_at", "device_id", "rtc_ok"},
    "readings": {"time", "device_id"},
}

SQL_ENSURE_SIGNAL_SCHEMA = """
CREATE TABLE IF NOT EXISTS public.device_signals (
    device_id   integer NOT NULL REFERENCES public.devices(id) ON DELETE CASCADE,
    idx         integer NOT NULL CHECK (idx >= 0 AND idx <= 255),
    name        text NOT NULL,
    unit        text,
    active      boolean NOT NULL DEFAULT true,
    updated_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (device_id, idx)
);

CREATE SCHEMA IF NOT EXISTS dashboard;

CREATE TABLE IF NOT EXISTS dashboard.signal_config (
    device_id    integer NOT NULL REFERENCES public.devices(id) ON DELETE CASCADE,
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

GRANT SELECT, INSERT, UPDATE ON public.device_signals TO ingest;
GRANT SELECT ON public.signals, public.customers, public.devices TO ingest;
GRANT USAGE ON SCHEMA dashboard TO ingest;
GRANT SELECT ON dashboard.signal_config TO ingest;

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
        RETURN;
    END IF;

    EXECUTE format('CREATE SCHEMA IF NOT EXISTS %I', s);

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

REVOKE EXECUTE ON FUNCTION refresh_customer_views(text) FROM PUBLIC;
"""


def existing_columns(cur, table):
    cur.execute(
        "SELECT column_name, data_type FROM information_schema.columns "
        "WHERE table_schema = 'public' AND table_name = %s",
        (table,),
    )
    return dict(cur.fetchall())


def sync_table(cur, table, wanted):
    have = existing_columns(cur, table)

    for name, col_type in wanted:
        if name not in have:
            cur.execute(f"ALTER TABLE {table} ADD COLUMN {name} {col_type}")
            print(f"  + added   {table}.{name}  ({col_type})")
        elif have[name] != col_type:
            print(f"  ! WARNING {table}.{name} is '{have[name]}' in the database "
                  f"but '{col_type}' in frame_format.py. Not changed automatically.")
        else:
            print(f"    ok      {table}.{name}")

    wanted_names = {name for name, _ in wanted}
    for name in have:
        if name not in wanted_names and name not in FIXED_COLUMNS[table]:
            print(f"  - unused  {table}.{name} is no longer in frame_format.py "
                  f"(kept, old data is safe; new rows will have it empty)")


def main():
    dsn = os.environ["DB_DSN"]
    with psycopg.connect(dsn, autocommit=True) as db:
        with db.cursor() as cur:
            print("frames:")
            sync_table(cur, "frames", HEADER_COLUMNS)
            print("readings:")
            sync_table(cur, "readings", RECORD_COLUMNS)

            print("signal metadata & views:")
            cur.execute(SQL_ENSURE_SIGNAL_SCHEMA)
            print("  ok      public.device_signals, dashboard.signal_config, refresh_customer_views()")

            cur.execute("SELECT project FROM customers ORDER BY project")
            projects = [row[0] for row in cur.fetchall()]
            for project in projects:
                cur.execute("SELECT refresh_customer_views(%s)", (project,))
                print(f"views refreshed for customer {project}")

    print("done")


if __name__ == "__main__":
    try:
        main()
    except psycopg.Error as e:
        print(f"database error: {e}", file=sys.stderr)
        sys.exit(1)