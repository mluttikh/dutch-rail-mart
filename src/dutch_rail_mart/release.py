"""Get the finished tables from this project's own release, and make a database of them.

``released.json`` lists the files, each with its fingerprint. So a version of the package always
gives the same rows, and a file that was changed or cut short is refused.
"""

from __future__ import annotations

import http.client
import json
import tempfile
import urllib.request
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import TYPE_CHECKING

from . import parquet
from .build import create, folder
from .schema.tables import metadata

if TYPE_CHECKING:
    from collections.abc import Callable

    import duckdb

BASE = "https://github.com/mluttikh/dutch-rail-mart/releases/download"
TIMEOUT = 60
CHUNK = 1 << 20


class DownloadError(Exception):
    """The files of the release aren't here, and can't be fetched."""


@dataclass(frozen=True)
class Release:
    """The files of one release of the data, under the name of its tag."""

    tag: str
    files: tuple[parquet.File, ...]

    def url(self, file: parquet.File) -> str:
        """Say where a file is."""
        return f"{BASE}/{self.tag}/{file.name}"


def listed(name: str = "released.json") -> Release:
    """Read a list of files that is in the package."""
    text = resources.files("dutch_rail_mart").joinpath(name).read_text(encoding="utf-8")
    data = json.loads(text)
    return Release(data["tag"], tuple(parquet.File(**f) for f in data["files"]))


def database(files: Path | None = None, say: Callable[[str], object] = lambda _: None) -> Path:
    """Give the path of the database with the released tables, and make it the first time.

    ``files`` is a folder that has the release's files already, or gets them.
    """
    release = listed()
    path = folder() / f"{release.tag}.duckdb"
    if not path.exists():
        files = files or folder() / release.tag
        fetch(release, files, say)
        with create(path) as con:
            parquet.fill(con, metadata, release.files, files)
        say(f"made {path}")
    return path


def fetch(release: Release, folder: Path, say: Callable[[str], object]) -> None:
    """Download the files that aren't in ``folder`` yet."""
    missing = [f for f in release.files if not (folder / f.name).exists()]
    if not missing:
        return
    folder.mkdir(parents=True, exist_ok=True)
    size = sum(f.size for f in missing) / 1e6
    say(f"downloading {release.tag}, {size:.0f} MB, this once")
    # In a folder of its own first, so that nothing half done is ever taken for a file.
    with tempfile.TemporaryDirectory(dir=folder, ignore_cleanup_errors=True) as tmp:
        for file in missing:
            try:
                _download(release.url(file), Path(tmp) / file.name)
            except (OSError, http.client.HTTPException) as exc:
                left = [f for f in missing if not (folder / f.name).exists()]
                msg = "\n".join(
                    [
                        f"can't download {file.name}: {exc}",
                        f"Without a connection, sample() works. Or put these files in {folder}:",
                        *(f"  {release.url(f)}" for f in left),
                    ]
                )
                raise DownloadError(msg) from exc
            try:
                file.check(Path(tmp)).replace(folder / file.name)
            except parquet.FileError as exc:
                msg = f"{release.url(file)} didn't arrive as it was released; try again"
                raise DownloadError(msg) from exc


def _download(url: str, path: Path) -> None:
    with urllib.request.urlopen(url, timeout=TIMEOUT) as reply, path.open("wb") as f:
        while chunk := reply.read(CHUNK):
            f.write(chunk)


def sample(con: duckdb.DuckDBPyConnection) -> None:
    """Fill an empty database with the day that is in the package."""
    with resources.as_file(resources.files("dutch_rail_mart").joinpath("sample")) as here:
        parquet.fill(con, metadata, listed("sample/files.json").files, here)
