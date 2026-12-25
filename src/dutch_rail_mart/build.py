"""Build the database from the files, and leave the old one alone until the new one is right."""

from __future__ import annotations

import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

import duckdb
import platformdirs

from . import checks, source, transform
from .load import load
from .schema.tables import metadata

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Iterable


class BuildError(Exception):
    """There is no new database, and the old one is as it was."""


def folder() -> Path:
    """Where the downloaded files and the database are, on this computer."""
    return Path(platformdirs.user_cache_dir("dutch-rail-mart", appauthor=False))


def empty(con: duckdb.DuckDBPyConnection) -> None:
    """Make the tables, with nothing in them."""
    con.execute(checks.sql("mart.sql"))
    con.execute(checks.sql("comments.sql"))


@contextmanager
def create(path: Path) -> Generator[duckdb.DuckDBPyConnection]:
    """Open a new database with empty tables, which takes its place only if all goes well."""
    if path.name.split(".")[0] == metadata.schema:
        msg = (
            f"call the file something else: in {path.name}, DuckDB can't tell the schema "
            f"{metadata.schema} from the file"
        )
        raise BuildError(msg)
    path.parent.mkdir(parents=True, exist_ok=True)
    # In a folder of its own, for somebody may be making the same one at this moment.
    with tempfile.TemporaryDirectory(dir=path.parent, ignore_cleanup_errors=True) as tmp:
        new = Path(tmp) / path.name
        with duckdb.connect(str(new)) as con:
            empty(con)
            yield con
        new.replace(path)


def build(
    months: Iterable[str],
    path: Path,
    files: Path | None = None,
    say: Callable[[str], object] = lambda _: None,
) -> Path:
    """Build a database from the source's files for a number of months, and give its path."""
    months = sorted(set(months))
    say(f"reading the files for {', '.join(months)}")
    read = source.read(months, files or folder() / "files")
    frames = transform.frames(read)

    with create(path) as con:
        counts = load(con, metadata, frames)
        for table, rows in counts.items():
            say(f"{table:<24}{rows:>12,} rows")
        count, broken = checks.run(con)
        # No claim of the model says how many rows there should be.
        for table, given in (
            ("fct_train_stop", read.stops.height),
            ("fct_disruption", read.disruptions.height),
        ):
            if counts[table] != given:
                broken.append(
                    checks.Broken(f"{table} has every row of the source", [(counts[table], given)])
                )
        if broken:
            msg = "\n".join(["the data breaks what the model says:", *map(str, broken)])
            raise BuildError(msg)
        say(f"{count} checks, and all is well")
    return path
