"""Look at files before they are released, for what no claim of the model says.

The model can't know that a month has half of its trains, or that a file was made before a column
was added. What is there already can tell.
"""

from __future__ import annotations

from calendar import monthrange
from typing import TYPE_CHECKING

import duckdb

from . import checks
from .schema.tables import metadata

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping
    from pathlib import Path

    from .parquet import File

#: A month is strange if it is this many times above or below all others. In 2024 and 2025 the
#: only one is June 2025, with a strike.
FACTOR = 1.5

#: The quietest day of a month, Christmas included, has at least this part of an ordinary one.
QUIET = 0.5

_MONTHS = """
WITH days AS (
    SELECT service_date_key // 100 AS month, service_date_key, count(*) AS stops,
        sum(arrival_cancelled::INTEGER) AS cancelled, count(arrival_cancelled) AS arrivals,
        sum(arrival_delay) AS delay, count(arrival_delay) AS arrived
    FROM read_parquet(?) GROUP BY ALL
)
SELECT month, count(*), min(stops) / avg(stops), avg(stops),
    100 * sum(cancelled) / sum(arrivals), sum(delay) / sum(arrived)
FROM days GROUP BY month ORDER BY month
"""


def lacking(con: duckdb.DuckDBPyConnection) -> dict[str, list[str]]:
    """Name the columns of the model that a database doesn't have, by table."""
    there = set(
        con.execute(
            "SELECT table_name, column_name FROM duckdb_columns() WHERE schema_name = ?",
            [metadata.schema],
        ).fetchall()
    )
    gone = {
        t.name: [c.name for c in t.columns if (t.name, c.name) not in there]
        for t in metadata.sorted_tables
    }
    return {name: columns for name, columns in gone.items() if columns}


def unfit(files: Mapping[File, Path]) -> list[str]:
    """Say which files have other columns than the model, and so can't be opened with it."""
    said = []
    with duckdb.connect() as con:
        con.execute(checks.sql("mart.sql"))
        for table in metadata.sorted_tables:
            model = _columns(con, f'"{table.schema}"."{table.name}"')
            for file, path in files.items():
                if file.table == table.name and (has := _columns(con, f"'{path}'")) != model:
                    names = ", ".join(sorted({n for n, _ in model ^ has}))
                    said.append(f"{file.name} has other columns than the model: {names}")
    return said


def _columns(con: duckdb.DuckDBPyConnection, relation: str) -> set[tuple[str, str]]:
    return {(n, kind) for n, kind, *_ in con.execute(f"DESCRIBE FROM {relation}").fetchall()}


def strange(files: Mapping[File, Path], months: Collection[str]) -> list[str]:
    """Say what is unlike all other months in these ``months``."""
    paths = [str(p) for f, p in files.items() if f.table == "fct_train_stop"]
    with duckdb.connect() as con:
        found = {
            f"{m // 100}-{m % 100:02}": v for m, *v in con.execute(_MONTHS, [paths]).fetchall()
        }
    said = []
    for month in sorted(months):
        days, quietest, *values = found[month]
        length = monthrange(int(month[:4]), int(month[5:]))[1]
        if days != length:
            said.append(f"{month} has trains on {days} of its {length} days")
        if quietest < QUIET:
            said.append(f"{month} has a day with {quietest:.0%} of its average number of stops")
        others = [v[2:] for m, v in found.items() if m != month]
        if not others:
            continue
        names = ("stops a day", "% of the arrivals cancelled", "minutes of delay on average")
        for name, value, *rest in zip(names, values, *others, strict=True):
            low, high = min(rest), max(rest)
            if not low / FACTOR <= value <= high * FACTOR:
                said.append(
                    f"{month} has {value:,.4g} {name}; the other months have "
                    f"{low:,.4g} to {high:,.4g}"
                )
    return said
