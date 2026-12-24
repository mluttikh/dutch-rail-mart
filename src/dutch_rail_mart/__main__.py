"""``dutch-rail-mart 2025-09 2025-10``: build the database for these months."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .build import DEFAULT_MONTHS, BuildError, build
from .load import LoadError
from .source import SourceError
from .transform import DataError


def main(argv: list[str] | None = None) -> int:
    """Run the command."""
    parser = argparse.ArgumentParser(
        prog="dutch-rail-mart", description="Build the database from the source's files."
    )
    parser.add_argument(
        "months", nargs="*", default=list(DEFAULT_MONTHS), metavar="MONTH", help="such as 2025-10"
    )
    parser.add_argument("--path", type=Path, help="where the database goes")
    parser.add_argument("--files", type=Path, help="where the source's files are kept")
    args = parser.parse_args(argv)
    try:
        path = build(args.months, args.path, args.files, say=print)
    except (BuildError, DataError, LoadError, SourceError) as exc:
        print(exc, file=sys.stderr)
        return 1
    print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
