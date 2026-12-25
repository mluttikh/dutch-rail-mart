"""Get the finished tables from this project's own releases, for the months that you want.

``released.json`` lists the files, each with its fingerprint. So a version of the package always
gives the same rows, and a file that was changed or cut short is refused.
"""

from __future__ import annotations

import http.client
import json
import re
import tempfile
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING

from . import checks, parquet
from .build import folder
from .schema.tables import metadata

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    import duckdb

BASE = "https://github.com/mluttikh/dutch-rail-mart/releases/download"
HERE = Path(__file__).parent
TIMEOUT = 60
CHUNK = 1 << 20


class DownloadError(Exception):
    """The files of the release aren't here, and can't be fetched."""


class MonthError(Exception):
    """There are no released tables for that month."""


def listed(path: Path = HERE / "released.json") -> list[parquet.File]:
    """Read a list of files."""
    return [parquet.File(**f) for f in json.loads(path.read_text(encoding="utf-8"))]


def months(files: Iterable[parquet.File]) -> list[str]:
    """Say which months the files have."""
    return sorted({f.part for f in files if f.part})


def select(files: list[parquet.File], want: str | Iterable[str] | None) -> list[parquet.File]:
    """Choose the files for some months, and those that every month needs.

    ``want`` has months and years, as in ``"2025-10"`` and ``"2025"``. Nothing means the last month.
    """
    there = months(files)
    if want is None:
        want = there[-1]
    chosen = set()
    for one in [want] if isinstance(want, str) else want:
        if not re.fullmatch(r"\d{4}(-\d\d)?", one):
            msg = (
                f"{one!r} isn't a month or a year; write it as 2025-10 or 2025. To open a "
                "database of your own, name it with path="
            )
            raise MonthError(msg)
        found = {m for m in there if m == one or m.startswith(f"{one}-")}
        if not found:
            msg = f"there is nothing for {one}: the released tables have {spans(there)}"
            raise MonthError(msg)
        chosen |= found
    if not chosen:
        msg = "name at least one month"
        raise MonthError(msg)
    return [f for f in files if f.part is None or f.part in chosen]


def spans(months: list[str]) -> str:
    """Say a list of months in short: ``2024-01 to 2025-12``."""
    number = [int(m[:4]) * 12 + int(m[5:]) for m in months]
    out: list[list[str]] = []
    for i, month in enumerate(months):
        if i and number[i] == number[i - 1] + 1:
            out[-1][1:] = [month]
        else:
            out.append([month])
    return ", ".join(" to ".join(s) for s in out)


def fetch(
    files: Iterable[parquet.File],
    at: Path | None = None,
    say: Callable[[str], object] = lambda _: None,
) -> dict[parquet.File, Path]:
    """Give the path of each file, and download those that aren't here yet.

    They are kept in ``folder()``, or in ``at``, which may have them already.
    """
    paths = {f: (at or folder() / f.tag) / f.name for f in files}
    missing = [f for f, path in paths.items() if not path.exists()]
    for file, path in paths.items():
        # A file is checked when it arrives. Somebody else's folder is checked each time.
        if at and file not in missing:
            file.check(path)
    if not missing:
        return paths
    say(f"downloading {sum(f.size for f in missing) / 1e6:.0f} MB, this once")

    def get(file: parquet.File) -> Exception | None:
        try:
            _download(file, paths[file])
        except (OSError, http.client.HTTPException, parquet.FileError) as exc:
            return exc
        return None

    with ThreadPoolExecutor(4) as pool:
        failed = [(f, exc) for f, exc in zip(missing, pool.map(get, missing), strict=True) if exc]
    if failed:
        file, exc = failed[0]
        if isinstance(exc, parquet.FileError):
            msg = f"{url(file)} didn't arrive as it was released; try again"
            raise DownloadError(msg) from exc
        msg = "\n".join(
            [
                f"can't download {file.name}: {exc}",
                "Without a connection, sample() works. Or put these files in a folder, and name it "
                "with files=:",
                *(f"  {url(f)}" for f, _ in failed),
            ]
        )
        raise DownloadError(msg) from exc
    return paths


def url(file: parquet.File) -> str:
    """Say where a file is."""
    return f"{BASE}/{file.tag}/{file.name}"


def _download(file: parquet.File, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # In a folder of its own first, so that nothing half done is ever taken for a file.
    with tempfile.TemporaryDirectory(dir=path.parent, ignore_cleanup_errors=True) as tmp:
        new = Path(tmp) / file.name
        with urllib.request.urlopen(url(file), timeout=TIMEOUT) as reply, new.open("wb") as f:
            while chunk := reply.read(CHUNK):
                f.write(chunk)
        file.check(new).replace(path)


def show(con: duckdb.DuckDBPyConnection, files: Mapping[parquet.File, Path]) -> None:
    """Open the files as the tables of the model."""
    parquet.show(con, metadata, files, checks.sql("comments.sql"))


def sample(con: duckdb.DuckDBPyConnection) -> None:
    """Open the day that is in the package."""
    here = HERE / "sample"
    show(con, {f: here / f.name for f in listed(here / "files.json")})
