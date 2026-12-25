"""Make a database of the released tables, or of the source's own files."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import parquet, release
from .build import BuildError, build, create
from .load import LoadError
from .schema.tables import metadata
from .source import SourceError
from .transform import DataError


def main(argv: list[str] | None = None) -> int:
    """Run the command."""
    parser = argparse.ArgumentParser(prog="dutch-rail-mart", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    get = commands.add_parser("get", help="make a database of released months")
    get.add_argument(
        "months", nargs="*", metavar="MONTH", help="such as 2025-10, or 2025; the last by default"
    )
    get.add_argument("--files", type=Path, help="a folder that has the released files already")
    make = commands.add_parser("build", help="build other months, from the source's own files")
    make.add_argument("months", nargs="+", metavar="MONTH", help="such as 2025-10")
    make.add_argument("--files", type=Path, help="where the source's files are kept")
    for command in (get, make):
        command.add_argument(
            "--path",
            type=Path,
            default=Path("dutch-rail.duckdb"),
            help="the database; default: %(default)s, here",
        )
    args = parser.parse_args(argv)
    try:
        if args.command == "get":
            chosen = release.select(release.listed(), args.months or None)
            paths = release.fetch(chosen, args.files, say=lambda s: print(s, file=sys.stderr))
            with create(args.path) as con:
                parquet.fill(con, metadata, paths)
            path = args.path
        else:
            path = build(args.months, args.path, args.files, say=print)
    except (
        BuildError,
        DataError,
        LoadError,
        SourceError,
        parquet.FileError,
        release.DownloadError,
        release.MonthError,
    ) as exc:
        print(exc, file=sys.stderr)
        return 1
    print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
