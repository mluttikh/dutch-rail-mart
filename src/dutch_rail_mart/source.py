"""Fetch the open data of Rijden de Treinen, and read it as it is.

Nothing is corrected here. A column that is gone or renamed stops the read, and so does a value
that is written in another way, because everything after it relies on both.
"""

from __future__ import annotations

import re
import shutil
import urllib.request
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING

import duckdb
import polars as pl

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from pathlib import Path

BASE = "https://opendata.rijdendetreinen.nl/public"

#: Before this month the source only has a file for a whole year.
FIRST_MONTH = "2023-01"

#: The lists with stations at home and abroad. There has been no newer one since.
STATION_LISTS = ("2017-05", "2019-07", "2020-01", "2022-01", "2023-09")

STOPS = {
    "Service:RDT-ID": "service_number",
    "Service:Date": "service_date",
    "Service:Type": "train_type",
    "Service:Company": "operator",
    "Service:Train number": "train_number",
    "Stop:RDT-ID": "stop_number",
    "Stop:Station code": "station",
    "Stop:Station name": "station_name",
    "Stop:Arrival time": "planned_arrival",
    "Stop:Arrival delay": "arrival_delay",
    "Stop:Arrival cancelled": "arrival_cancelled",
    "Stop:Departure time": "planned_departure",
    "Stop:Departure delay": "departure_delay",
    "Stop:Departure cancelled": "departure_cancelled",
    "Stop:Planned platform": "planned_platform",
    "Stop:Actual platform": "actual_platform",
}
DISRUPTIONS = {
    "rdt_id": "disruption_number",
    "ns_lines": "affected_lines",
    "rdt_station_codes": "station_codes",
    "cause_nl": "cause",
    "cause_en": "cause_en",
    "statistical_cause_nl": "statistical_cause",
    "statistical_cause_en": "statistical_cause_en",
    "cause_group": "cause_group",
    "start_time": "started_at",
    "end_time": "ended_at",
    "duration_minutes": "duration",
}
STATIONS = {
    "code": "station_code",
    "name_long": "station_name",
    "type": "station_type",
    "country": "country_code",
    "geo_lat": "latitude",
    "geo_lng": "longitude",
}


#: How the values are written, by our name for the column, each with an example.
_DAY, _MINUTES, _FLAG = (r"\d{4}-\d\d-\d\d", "2025-10-28"), (r"\d+", "5"), (r"true|false", "true")
_ZONED = (r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d", "2025-10-28T09:30:00+01:00")
_TIME = (r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", "2025-10-28 09:30:00")
SHAPES = {
    "service_date": _DAY,
    "planned_arrival": _ZONED,
    "planned_departure": _ZONED,
    "arrival_delay": _MINUTES,
    "departure_delay": _MINUTES,
    "arrival_cancelled": _FLAG,
    "departure_cancelled": _FLAG,
    "started_at": _TIME,
    "ended_at": _TIME,
    "duration": _MINUTES,
}


class SourceError(Exception):
    """A file of the source isn't what this package knows how to read."""


@dataclass(frozen=True)
class Source:
    """The files as they are: every value is text, and only the names are ours.

    ``disruptions`` are those that began in the months. ``causes`` has all of the same years,
    because a cause may get its group in another month.
    """

    stops: pl.DataFrame
    disruptions: pl.DataFrame
    causes: pl.DataFrame
    stations: Mapping[date, pl.DataFrame]


def names(months: Iterable[str], folder: Path) -> dict[str, list[str]]:
    """Name the files that a number of months need, by what they hold.

    The source has the trains by month and by year. A year that is in ``folder`` will do.
    """
    months = sorted(set(months))
    if not months:
        msg = "name at least one month, such as 2025-10"
        raise SourceError(msg)
    for month in months:
        if not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", month):
            msg = f"{month} isn't a month; write it as 2025-10"
            raise SourceError(msg)
        if month < FIRST_MONTH:
            msg = f"there is no file for {month}: the source has months from {FIRST_MONTH}"
            raise SourceError(msg)
    return {
        "stops": [_trains(m, folder) for m in months],
        "disruptions": [
            f"disruptions/disruptions-{y}.csv" for y in sorted({m[:4] for m in months})
        ],
        "stations": [f"stations/stations-{m}.csv" for m in STATION_LISTS],
    }


def _trains(month: str, folder: Path) -> str:
    name, year = (f"services/services-{part}.csv.gz" for part in (month, month[:4]))
    return year if (folder / year).exists() and not (folder / name).exists() else name


def fetch(files: Iterable[str], folder: Path) -> None:
    """Download the files that aren't in ``folder`` yet.

    The site may refuse a download by a program. That is its right, so the message then names
    every file that is missing, to download in a browser.
    """
    missing = [name for name in files if not (folder / name).exists()]
    for name in missing:
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_name(path.name + ".part")
        try:
            with (
                urllib.request.urlopen(f"{BASE}/{name}", timeout=60) as reply,
                part.open("wb") as f,
            ):
                shutil.copyfileobj(reply, f)
        except OSError as exc:
            part.unlink(missing_ok=True)
            left = [n for n in missing if not (folder / n).exists()]
            msg = "\n".join(
                [
                    f"can't download {name}: {exc}",
                    "Download these in a browser, each into the folder named after it:",
                    *(f"  {BASE}/{n}\n    -> {(folder / n).parent}" for n in left),
                ]
            )
            raise SourceError(msg) from exc
        # Renamed at the end, so that a download that stopped halfway isn't taken for a file.
        part.replace(path)


def read(months: Iterable[str], folder: Path) -> Source:
    """Read the files for ``months``, such as ``2025-10``, downloading what isn't there."""
    months = sorted(set(months))
    files = names(months, folder)
    fetch([name for group in files.values() for name in group], folder)
    disruptions = pl.concat([_table(folder / n, DISRUPTIONS) for n in files["disruptions"]])
    return Source(
        stops=pl.concat(
            [_month(folder / n, m) for n, m in zip(files["stops"], months, strict=True)]
        ),
        disruptions=disruptions.filter(pl.col("started_at").str.slice(0, 7).is_in(months)),
        causes=disruptions,
        stations={
            date(int(m[:4]), int(m[5:]), 1): _table(folder / n, STATIONS)
            for m, n in zip(STATION_LISTS, files["stations"], strict=True)
        },
    )


def _month(path: Path, month: str) -> pl.DataFrame:
    """Read the trains of a month, from its own file or from that of its year."""
    if month in path.name:
        return _table(path, STOPS)
    # A year is too much to have in memory as text. DuckDB drops the other months as it reads.
    with duckdb.connect() as con:
        frame = con.execute(
            'SELECT * FROM read_csv(?, all_varchar=true) WHERE starts_with("Service:Date", ?)',
            [str(path), month],
        ).pl()
    return _named(frame, path, STOPS)


def _table(path: Path, columns: Mapping[str, str]) -> pl.DataFrame:
    return _named(pl.read_csv(path, infer_schema=False), path, columns)


def _named(frame: pl.DataFrame, path: Path, columns: Mapping[str, str]) -> pl.DataFrame:
    gone = [c for c in columns if c not in frame.columns]
    if gone:
        msg = f"{path.name} has no column {', '.join(gone)}; it has {', '.join(frame.columns)}"
        raise SourceError(msg)
    for theirs, ours in columns.items():
        if ours in SHAPES:
            shape, example = SHAPES[ours]
            odd = frame.filter(~pl.col(theirs).str.contains(f"^(?:{shape})$"))[theirs]
            if odd.len():
                msg = (
                    f"{path.name}: {theirs} has {odd[0]!r}, where we know values such as "
                    f"{example!r} ({odd.len():,} of {frame.height:,} rows)"
                )
                raise SourceError(msg)
    return frame.select(pl.col(theirs).alias(ours) for theirs, ours in columns.items())
