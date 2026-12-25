"""Run the checks that varda writes, and say which claims the data breaks.

This file has no railway in it either, for the same reason as ``load.py``.
"""

from __future__ import annotations

from dataclasses import dataclass
from importlib import resources
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import duckdb

FILES = ("assertions.sql", "expectations.sql", "binding_assertions.sql")


@dataclass(frozen=True)
class Broken:
    """A claim of the model that the data breaks, with a few of the rows that do."""

    claim: str
    rows: list[tuple[Any, ...]]

    def __str__(self) -> str:
        """Say it in a line: the claim, the rows that break it, and what to do about it."""
        claim, _, advice = self.claim.partition(". ")
        said = f"{claim}: {', '.join(map(str, self.rows))}"
        return f"{said}. {advice}" if advice else said


def sql(name: str) -> str:
    """Read one of the generated files."""
    return resources.files("dutch_rail_mart.schema").joinpath(name).read_text(encoding="utf-8")


def run(con: duckdb.DuckDBPyConnection) -> tuple[int, list[Broken]]:
    """Run every check. Give how many there were, and those that found something."""
    count, broken = 0, []
    for name in FILES:
        for statement in con.extract_statements(sql(name)):
            count += 1
            rows = con.execute(statement).fetchmany(5)
            if rows:
                broken.append(Broken(_claim(statement.query), rows))
    return count, broken


def _claim(query: str) -> str:
    """Read the comment above a query, which says what it checks."""
    lines = [s.strip() for s in query.strip().splitlines()]
    until = next(i for i, s in enumerate(lines) if not s.startswith("--"))
    above = "\n".join(s.removeprefix("--").strip() for s in lines[:until])
    # The first query also has the file's own introduction above it.
    return above.split("\n\n")[-1].replace("\n", " ").strip()
