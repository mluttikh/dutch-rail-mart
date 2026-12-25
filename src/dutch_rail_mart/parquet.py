"""Write a filled mart to Parquet files, and fill an empty one with them.

There is no railway in this file either, for the same reason as in ``load.py``. DuckDB can't
always open a database that a newer DuckDB wrote. Everything reads Parquet.
"""

from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from pathlib import Path

    import duckdb
    import sqlalchemy as sa


class FileError(Exception):
    """A file isn't what the list says."""


@dataclass(frozen=True)
class File:
    """A file with rows of one table. A table may have several."""

    name: str
    table: str
    rows: int
    size: int
    sha256: str

    def check(self, folder: Path) -> Path:
        """Give the path of the file in ``folder``, if it is this one, byte for byte."""
        path = folder / self.name
        if path.stat().st_size != self.size or digest(path) != self.sha256:
            msg = f"{path} isn't the file it should be; delete it, to get it again"
            raise FileError(msg)
        return path


def digest(path: Path) -> str:
    """Give a file's fingerprint."""
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def write(
    con: duckdb.DuckDBPyConnection,
    metadata: sa.MetaData,
    folder: Path,
    about: Mapping[str, str],
    where: Mapping[str, str] | None = None,
) -> list[File]:
    """Write each table to a file, and list the files.

    ``about`` goes into each file, as names with a value. ``where`` has a condition for the
    tables that don't go in whole. The rows stay in the order they were loaded in,
    which keeps the files small, and gives the same bytes each time.
    """
    folder.mkdir(parents=True, exist_ok=True)
    said = ", ".join(f"{_name(k)}: {_text(v)}" for k, v in about.items())
    files = []
    for table in metadata.sorted_tables:
        path = folder / f"{table.name}.parquet"
        only = f" WHERE {where[table.name]}" if where and table.name in where else ""
        ((rows,),) = con.execute(
            f"COPY (SELECT * FROM {_full(table)}{only}) TO {_text(str(path))} "
            "(FORMAT parquet, COMPRESSION zstd, COMPRESSION_LEVEL 19, "
            f"KV_METADATA {{{said}}})"
        ).fetchall()
        files.append(File(path.name, table.name, rows, path.stat().st_size, digest(path)))
    return files


def fill(
    con: duckdb.DuckDBPyConnection, metadata: sa.MetaData, files: Iterable[File], folder: Path
) -> dict[str, int]:
    """Insert the files into the tables, and say how many rows each table got."""
    tables = {t.name: t for t in metadata.tables.values()}
    counts = dict.fromkeys(tables, 0)
    for file in files:
        path = file.check(folder)
        con.execute(
            f"INSERT INTO {_full(tables[file.table])} BY NAME "
            f"SELECT * FROM read_parquet({_text(str(path))})"
        )
        counts[file.table] += file.rows
    return counts


def listed(files: Iterable[File]) -> list[dict[str, str | int]]:
    """Make the list into what JSON can hold."""
    return [asdict(f) for f in files]


def _full(table: sa.Table) -> str:
    return f"{_name(table.schema or 'main')}.{_name(table.name)}"


def _name(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _text(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"
