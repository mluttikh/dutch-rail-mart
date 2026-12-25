"""Every stop of every passenger train in the Netherlands, as a DuckDB star schema.

>>> import dutch_rail_mart as rail
>>> con = rail.sample()  # one day, from the package itself
>>> con.table("fct_train_stop", database="mart").count().execute()
65685
>>> con = rail.connect()  # doctest: +SKIP
"""

from __future__ import annotations

import sys
import warnings
from pathlib import Path
from typing import TYPE_CHECKING

import ibis

from . import guard, release
from .build import BuildError, build, folder
from .load import LoadError
from .parquet import FileError
from .release import DownloadError, MonthError
from .source import SourceError
from .transform import DataError

if TYPE_CHECKING:
    from collections.abc import Iterable

    from ibis.backends.duckdb import Backend

__all__ = [
    "BuildError",
    "DataError",
    "DownloadError",
    "FileError",
    "LoadError",
    "MonthError",
    "SourceError",
    "build",
    "connect",
    "folder",
    "months",
    "sample",
]


def connect(
    months: str | Iterable[str] | None = None,
    *,
    files: Path | str | None = None,
    path: Path | str | None = None,
) -> Backend:
    """Open the tables with Ibis, for the months that you want.

    ``months`` is a month as in ``"2025-10"``, a year as in ``"2025"``, or several of them.
    Without it you get the last month there is. Each month is downloaded once, about 13 MB, and
    kept in ``folder()``. ``files`` names another folder, which may have the files already.

    ``path`` opens a database that you made yourself instead, with ``build()`` or the command.
    """
    if path is not None:
        con = ibis.duckdb.connect(path, read_only=True)
        if gone := guard.lacking(con.con):
            columns = "; ".join(
                f"{table} lacks {', '.join(names)}" for table, names in gone.items()
            )
            warnings.warn(
                f"{path} was made with another version of this package: {columns}. Make it again "
                "to have them",
                stacklevel=2,
            )
        return con
    chosen = release.select(release.listed(), months)
    here = Path(files) if files else None
    paths = release.fetch(chosen, here, say=lambda line: print(line, file=sys.stderr))
    con = ibis.duckdb.connect()
    release.show(con.con, paths)
    return con


def months() -> list[str]:
    """List the months that ``connect()`` can open."""
    return release.months(release.listed())


def sample() -> Backend:
    """Open one ordinary day, Tuesday 28 October 2025, without a connection to the internet.

    It has the tables of the whole, with the same keys.
    """
    con = ibis.duckdb.connect()
    release.sample(con.con)
    return con
