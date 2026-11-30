from __future__ import annotations

import sqlite3
from typing import Any, Sequence

from .util import quote_ident


def fetch_sample_rows(
    connection: sqlite3.Connection,
    table_name: str,
    columns: Sequence[str],
    limit: int,
    seed: int,
) -> list[dict[str, Any]]:
    """Fetch a deterministic pseudo-random sample using one shared row set."""
    if limit < 0:
        raise ValueError("sample limit must not be negative")
    if limit == 0 or not columns:
        return []

    quoted_columns = ", ".join(quote_ident(column) for column in columns)
    quoted_table = quote_ident(table_name)
    sql = (
        f"SELECT {quoted_columns} FROM {quoted_table} "
        "ORDER BY ((rowid * 1103515245 + ?) % 2147483647), rowid "
        "LIMIT ?"
    )
    try:
        cursor = connection.execute(sql, (int(seed), int(limit)))
    except sqlite3.OperationalError:
        # WITHOUT ROWID tables cannot use the deterministic rowid ordering.
        fallback = f"SELECT {quoted_columns} FROM {quoted_table} LIMIT ?"
        cursor = connection.execute(fallback, (int(limit),))

    rows = cursor.fetchall()
    column_names = [description[0] for description in cursor.description or ()]
    return [dict(zip(column_names, tuple(row))) for row in rows]

