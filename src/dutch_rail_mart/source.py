"""Fetch the open data of Rijden de Treinen, and read it as it is.

Nothing is corrected here. A column that is gone or renamed stops the read, because
everything after it would otherwise work with less than it thinks it has.
"""

from __future__ import annotations

import re
import shutil
import urllib.request
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING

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


class SourceError(Exception):
    """A file of the source isn't what this package knows how to read."""


@dataclass(frozen=True)
class Source:
    """The files as they are: every value is text, and only the names are ours."""

    stops: pl.DataFrame
    disruptions: pl.DataFrame
    stations: Mapping[date, pl.DataFrame]


def names(months: Iterable[str]) -> dict[str, list[str]]:
    """Name the files that a number of months need, by what they hold."""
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
        "stops": [f"services/services-{m}.csv.gz" for m in months],
        "disruptions": [
            f"disruptions/disruptions-{y}.csv" for y in sorted({m[:4] for m in months})
        ],
        "stations": [f"stations/stations-{m}.csv" for m in STATION_LISTS],
    }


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
    files = names(months)
    fetch([name for group in files.values() for name in group], folder)
    return Source(
        stops=pl.concat([_table(folder / n, STOPS) for n in files["stops"]]),
        disruptions=pl.concat([_table(folder / n, DISRUPTIONS) for n in files["disruptions"]]),
        stations={
            date(int(m[:4]), int(m[5:]), 1): _table(folder / n, STATIONS)
            for m, n in zip(STATION_LISTS, files["stations"], strict=True)
        },
    )


def _table(path: Path, columns: Mapping[str, str]) -> pl.DataFrame:
    frame = pl.read_csv(path, infer_schema=False)
    gone = [c for c in columns if c not in frame.columns]
    if gone:
        msg = f"{path.name} has no column {', '.join(gone)}; it has {', '.join(frame.columns)}"
        raise SourceError(msg)
    return frame.select(pl.col(theirs).alias(ours) for theirs, ours in columns.items())
