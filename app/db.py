"""
Database connection.

Every request gets its own connection and gives it back when the request ends.
`autocommit=True` means each statement is saved immediately, UNLESS we wrap a group
of statements in `with conn.transaction():`, which turns them into one
all-or-nothing unit (BEGIN ... COMMIT, or ROLLBACK if an error is raised).
"""

import os
from collections.abc import Iterator

import psycopg
from psycopg.rows import dict_row

# Which database to use. Can be overridden with an environment variable,
# e.g. DATABASE_URL="dbname=parceltrack_test" for tests.
DATABASE_URL = os.getenv("DATABASE_URL", "dbname=parceltrack")


def get_conn() -> Iterator[psycopg.Connection]:
    """FastAPI dependency: open a connection for one request, always close it."""
    # row_factory=dict_row -> each row comes back as a dict: {"awb_number": "...", ...}
    with psycopg.connect(DATABASE_URL, autocommit=True, row_factory=dict_row) as conn:
        yield conn
