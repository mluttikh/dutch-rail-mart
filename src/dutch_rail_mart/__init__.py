"""Every stop of every passenger train in the Netherlands, as a DuckDB star schema.

>>> import dutch_rail_mart as rail
>>> con = rail.connect()  # doctest: +SKIP
>>> stops = con.table("fct_train_stop", database="mart")  # doctest: +SKIP
"""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

import ibis

from .build import BuildError, build, default, folder
from .load import LoadError
from .source import SourceError
from .transform import DataError

if TYPE_CHECKING:
    from pathlib import Path

    from ibis.backends.duckdb import Backend

__all__ = ["BuildError", "DataError", "LoadError", "SourceError", "build", "connect", "folder"]


def connect(path: Path | None = None) -> Backend:
    """Open the database with Ibis, read-only. The first time, it is built.

    That downloads about 40 MB: the trains of October 2025, the disruptions of that year and
    the lists of stations. ``build()`` takes other months.
    """
    path = path or default()
    if not path.exists():
        build(path=path, say=lambda line: print(line, file=sys.stderr))
    return ibis.duckdb.connect(path, read_only=True)
