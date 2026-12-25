"""The command ``dutch-rail-mart``: get the released database, or build one."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import release
from .build import BuildError, build
from .load import LoadError
from .parquet import FileError
from .source import SourceError
from .transform import DataError


def main(argv: list[str] | None = None) -> int:
    """Run the command."""
    parser = argparse.ArgumentParser(prog="dutch-rail-mart", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    get = commands.add_parser("get", help="download the released tables, and print where they are")
    get.add_argument("--files", type=Path, help="a folder that has the release's files already")
    make = commands.add_parser("build", help="build other months, from the source's own files")
    make.add_argument("months", nargs="+", metavar="MONTH", help="such as 2025-10")
    make.add_argument(
        "--path", type=Path, default=Path("dutch-rail.duckdb"), help="default: %(default)s, here"
    )
    make.add_argument("--files", type=Path, help="where the source's files are kept")
    args = parser.parse_args(argv)
    try:
        if args.command == "get":
            path = release.database(args.files, say=lambda line: print(line, file=sys.stderr))
        else:
            path = build(args.months, args.path, args.files, say=print)
    except (BuildError, DataError, FileError, LoadError, SourceError, release.DownloadError) as exc:
        print(exc, file=sys.stderr)
        return 1
    print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
