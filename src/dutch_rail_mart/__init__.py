"""Every stop of every passenger train in the Netherlands, as a DuckDB star schema.

>>> import dutch_rail_mart as rail
>>> con = rail.sample()  # one day, from the package itself
>>> con.table("fct_train_stop", database="mart").count().execute()
65685
>>> con = rail.connect()  # doctest: +SKIP
"""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

import ibis

from . import release
from .build import BuildError, build, empty, folder
from .load import LoadError
from .parquet import FileError
from .release import DownloadError
from .source import SourceError
from .transform import DataError

if TYPE_CHECKING:
    from pathlib import Path

    from ibis.backends.duckdb import Backend

__all__ = [
    "BuildError",
    "DataError",
    "DownloadError",
    "FileError",
    "LoadError",
    "SourceError",
    "build",
    "connect",
    "folder",
    "sample",
]


def connect(path: Path | str | None = None, *, files: Path | None = None) -> Backend:
    """Open the database with Ibis, read-only.

    Without a ``path`` that is the released one: every train of October 2025, and the
    disruptions of that year. The first time, this downloads 13 MB into ``folder()`` and makes
    the database there. ``files`` names a folder that has the release's files already.

    ``path`` is a database that you built yourself, with ``build()``.
    """
    if path is None:
        path = release.database(files, say=lambda line: print(line, file=sys.stderr))
    return ibis.duckdb.connect(path, read_only=True)


def sample() -> Backend:
    """Open one ordinary day, Tuesday 28 October 2025, without a connection to the internet.

    It has the tables of the whole, with the same keys. It is in memory, so whatever you change
    is gone afterwards.
    """
    con = ibis.duckdb.connect()
    empty(con.con)
    release.sample(con.con)
    return con
