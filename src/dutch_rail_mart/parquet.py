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
    """A file with rows of one table: all of them, or those of one ``part``, such as a month.

    ``tag`` names the release that has the file. It keeps that when a later release doesn't
    change it.
    """

    name: str
    table: str
    part: str | None
    tag: str
    rows: int
    size: int
    sha256: str

    def check(self, path: Path) -> Path:
        """Give the path back, if this file is there, byte for byte."""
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
    table: sa.Table,
    folder: Path,
    *,
    tag: str,
    about: Mapping[str, str],
    part: str | None = None,
    where: str = "true",
) -> File:
    """Write a table to a file.

    ``about`` goes into the file, as names with a value. ``where`` chooses the rows, if it is
    only a part of the table. The rows stay in the order they were loaded in, which keeps the
    file small, and gives the same bytes each time.
    """
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (f"{table.name}-{part}.parquet" if part else f"{table.name}.parquet")
    said = ", ".join(f"{_name(k)}: {_text(v)}" for k, v in about.items())
    ((rows,),) = con.execute(
        f"COPY (SELECT * FROM {_full(table)} WHERE {where}) TO {_text(str(path))} "
        "(FORMAT parquet, COMPRESSION zstd, COMPRESSION_LEVEL 19, "
        f"KV_METADATA {{{said}}})"
    ).fetchall()
    return File(path.name, table.name, part, tag, rows, path.stat().st_size, digest(path))


def same(con: duckdb.DuckDBPyConnection, one: Path, two: Path) -> bool:
    """Say whether two files have the same columns and rows, whoever wrote them."""
    a, b = (f"SELECT * FROM read_parquet({_text(str(p))})" for p in (one, two))
    if con.execute(f"DESCRIBE {a}").fetchall() != con.execute(f"DESCRIBE {b}").fetchall():
        return False
    return not con.execute(
        f"(({a}) EXCEPT ALL ({b})) UNION ALL (({b}) EXCEPT ALL ({a})) LIMIT 1"
    ).fetchall()


def fill(con: duckdb.DuckDBPyConnection, metadata: sa.MetaData, files: Mapping[File, Path]) -> None:
    """Insert the files into the tables."""
    tables = {t.name: t for t in metadata.tables.values()}
    for file, path in files.items():
        con.execute(
            f"INSERT INTO {_full(tables[file.table])} BY NAME "
            f"SELECT * FROM read_parquet({_text(str(path))})"
        )


def show(
    con: duckdb.DuckDBPyConnection, metadata: sa.MetaData, files: Mapping[File, Path], comments: str
) -> None:
    """Make a view of each table, which reads the files where they are.

    ``comments`` is the SQL that explains the tables and columns.
    """
    con.execute(f"CREATE SCHEMA IF NOT EXISTS {_name(metadata.schema or 'main')}")
    for table in metadata.sorted_tables:
        paths = ", ".join(_text(str(p)) for f, p in files.items() if f.table == table.name)
        con.execute(f"CREATE VIEW {_full(table)} AS SELECT * FROM read_parquet([{paths}])")
    for statement in con.extract_statements(comments):
        con.execute(statement.query.replace("COMMENT ON TABLE", "COMMENT ON VIEW", 1))


def listed(files: Iterable[File]) -> list[dict[str, str | int | None]]:
    """Make the list into what JSON can hold."""
    return [asdict(f) for f in files]


def _full(table: sa.Table) -> str:
    return f"{_name(table.schema or 'main')}.{_name(table.name)}"


def _name(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _text(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"
