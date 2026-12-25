"""Add months to the released files. What was released keeps its keys, and so its files.

A month is built on the dimensions of all months before it. The same month again gives the same
rows, and then its file stays the one that was released.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import duckdb
import polars as pl

from . import parquet, source
from .build import empty, fill
from .schema.tables import metadata

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping
    from pathlib import Path

    import sqlalchemy as sa


def update(
    months: Iterable[str],
    files: Path,
    *,
    old: Mapping[parquet.File, Path],
    out: Path,
    tag: str,
    about: Mapping[str, str],
    say: Callable[[str], object] = lambda _: None,
) -> list[parquet.File]:
    """Write the files of ``months``, and list all files that the release then has.

    ``files`` has the source's files. ``old`` has the released ones that matter: every
    dimension, and the months to make again. Only what is new or changed is left in ``out``.
    """
    before = {(f.table, f.part): (f, path) for f, path in old.items()}
    known = {f.table: pl.read_parquet(path) for f, path in old.items() if f.part is None}
    made: list[parquet.File] = []

    def write(con: duckdb.DuckDBPyConnection, table: sa.Table, part: str | None) -> None:
        file = parquet.write(con, table, out, tag=tag, about=about, part=part)
        was, path = before.get((file.table, part), (None, None))
        if was and path and parquet.same(con, path, out / file.name):
            (out / file.name).unlink()
            file = was
        else:
            say(f"  {file.name}: {file.rows:,} rows, {'changed' if was else 'new'}")
        made.append(file)

    months = sorted(set(months))
    source.names(months, files)  # what can't be is refused before the first is made
    dimensions = [t for t in metadata.sorted_tables if t.info["role"] == "DIMENSION"]
    for month in months:
        say(month)
        with duckdb.connect() as con:
            empty(con)
            fill(con, [month], files, known)
            for table in metadata.sorted_tables:
                if table not in dimensions:
                    write(con, table, month)
            known = {t.name: con.table(f'"{t.schema}"."{t.name}"').pl() for t in dimensions}
            if month == months[-1]:
                for table in dimensions:
                    write(con, table, None)
    return made
