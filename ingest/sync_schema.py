"""Bring the database in line with frame_format.py.

Run it with scripts/sync_schema.sh (it needs the database admin password).
It is safe to run any number of times.

What it does:
  1. Adds a column to frames/readings for every new field in frame_format.py
  2. Warns about columns whose type changed, or that are no longer in the format
     (it never deletes or changes existing columns: your old data stays)
  3. Rebuilds every customer's views so customers can see the new columns
"""
import os
import sys

import psycopg

from decoder import HEADER_COLUMNS, RECORD_COLUMNS

FIXED_COLUMNS = {
    "frames": {"time", "received_at", "device_id", "rtc_ok"},
    "readings": {"time", "device_id"},
}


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
