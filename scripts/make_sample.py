"""Cut the small sample in tests/data out of the source's own files.

    python scripts/make_sample.py FOLDER

FOLDER is where the files are, as in ``dutch-rail-mart --files FOLDER``. The rows are the
source's, unchanged. Only which rows there are is chosen, so that each case that once went
wrong is in it.
"""

from __future__ import annotations

import gzip
import sys
from pathlib import Path

import polars as pl

from dutch_rail_mart.source import STATION_LISTS

OUT = Path(__file__).parent.parent / "tests" / "data"

#: One in so many train services, by its number.
ONE_IN = 1500


def main(folder: Path) -> None:
    """Write the sample."""
    stops = pl.read_csv(folder / "services/services-2025-10.csv.gz", infer_schema=False)
    service = pl.col("Service:RDT-ID")
    odd = pl.concat(
        [
            # A station in no list, a train with an odd operator, and the night the clock changed.
            stops.filter(pl.col("Stop:Station code") == "EHMO").head(1),
            stops.filter(pl.col("Service:Company") == "202").head(1),
            stops.filter(pl.col("Stop:Departure time").str.starts_with("2025-10-26T02:")).head(2),
            stops.filter(pl.col("Service:Type") == "Taxibus ipv trein").head(1),
        ]
    )["Service:RDT-ID"].unique()
    stops = stops.filter((service.cast(pl.Int64) % ONE_IN == 0) | service.is_in(odd.to_list()))
    write("services/services-2025-10.csv.gz", stops)

    disruptions = pl.read_csv(folder / "disruptions/disruptions-2025.csv", infer_schema=False)
    told = pl.col("cause_nl") != pl.col("statistical_cause_nl")
    disruptions = disruptions.filter(told | (pl.col("rdt_id").cast(pl.Int64) % 60 == 0))
    write("disruptions/disruptions-2025.csv", disruptions)

    named = disruptions["rdt_station_codes"].str.split(",").explode().str.strip_chars()
    used = {*stops["Stop:Station code"], *named, "AC", "AMF", "ALESS"}
    for month in STATION_LISTS:
        name = f"stations/stations-{month}.csv"
        write(
            name, pl.read_csv(folder / name, infer_schema=False).filter(pl.col("code").is_in(used))
        )


def write(name: str, frame: pl.DataFrame) -> None:
    """Write a file of the sample, with the same bytes each time."""
    path = OUT / name
    path.parent.mkdir(parents=True, exist_ok=True)
    data = frame.write_csv().encode()
    path.write_bytes(gzip.compress(data, mtime=0) if name.endswith(".gz") else data)
    print(f"{name}: {frame.height} rows, {path.stat().st_size:,} bytes")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
