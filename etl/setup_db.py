"""
Build the whole database from scratch with one command:
schema -> sample data -> load the 1,000-parcel CSV feed.

Works on any PostgreSQL (local or cloud), because it runs the SQL
files through Python instead of needing the `psql` tool installed.

    .venv/bin/python -m etl.setup_db
    DATABASE_URL="postgresql://user:pass@host/db" .venv/bin/python -m etl.setup_db

WARNING: this drops and recreates every table. All existing data is deleted.
"""

from pathlib import Path

import psycopg

from app.db import DATABASE_URL
from etl import load_data

DB_DIR = Path(__file__).resolve().parent.parent / "db"


def main():
    with psycopg.connect(DATABASE_URL, autocommit=True) as conn:
        for name in ("schema.sql", "seed.sql"):
            conn.execute((DB_DIR / name).read_text())  # a file with several statements runs as one script
            print(f"ran db/{name}")
    load_data.main(argv=[])


if __name__ == "__main__":
    main()
