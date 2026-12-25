"""Write the files of a data release, the list of them, and the sample in the package.

    dutch-rail-mart build 2025-10
    python scripts/make_release.py data-2025-10 dutch-rail.duckdb

The files go to ``dist/TAG``. The last line says how to release them. That is done from the
computer that has the source's files, since the source refuses downloads by a program. The
files come before a release of the package, whose list names them.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import duckdb

from dutch_rail_mart import parquet
from dutch_rail_mart.schema.tables import metadata

ROOT = Path(__file__).parent.parent
PACKAGE = ROOT / "src" / "dutch_rail_mart"

ABOUT = {
    "source": "Rijden de Treinen, https://www.rijdendetreinen.nl/en/open-data",
    "license": "CC BY 4.0, https://creativecommons.org/licenses/by/4.0/",
    "changes": "Shaped into tables; cancelled stops have no delay; a few coordinates repaired",
    "made_with": "https://github.com/mluttikh/dutch-rail-mart",
}
#: An ordinary day: 6.0% of the arrivals were late, and 6.1% in the whole month.
DAY = 20251028

NOTES = """\
The tables of [dutch-rail-mart](https://github.com/mluttikh/dutch-rail-mart) as Parquet files,
for the trains of {months} and the disruptions of {years}. The Python package downloads them
by itself. Anything that reads Parquet can use them too.

The data comes from [Rijden de Treinen](https://www.rijdendetreinen.nl/en/open-data). The trains
and the disruptions are under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), the
stations under [CC0](https://creativecommons.org/publicdomain/zero/1.0/). We shaped it into tables,
gave cancelled stops no delay, and repaired a few coordinates.

[What the tables and columns mean](https://mluttikh.github.io/dutch-rail-mart/)

| File | Rows |
|---|---|
{files}
"""


def save(path: Path, tag: str, files: list[parquet.File]) -> None:
    """Write a list of files."""
    data = {"tag": tag, "files": parquet.listed(files)}
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def main(tag: str, database: Path) -> None:
    """Write it all."""
    out, sample = ROOT / "dist" / tag, PACKAGE / "sample"
    for folder in (out, sample):
        shutil.rmtree(folder, ignore_errors=True)
    with duckdb.connect(str(database), read_only=True) as con:
        files = parquet.write(con, metadata, out, ABOUT)
        day = {
            "fct_train_stop": f"service_date_key = {DAY}",
            "fct_disruption": f"start_date_key = {DAY}",
            "fct_disruption_station": f"start_date_key = {DAY}",
        }
        save(sample / "files.json", tag, parquet.write(con, metadata, sample, ABOUT, day))
        months, years = (
            ", ".join(
                v
                for (v,) in con.execute(
                    f"SELECT DISTINCT {column}::VARCHAR FROM mart.{fact} "
                    f"JOIN mart.dim_date ON date_key = {key} ORDER BY 1"
                ).fetchall()
            )
            for column, fact, key in (
                ("calendar_month", "fct_train_stop", "service_date_key"),
                ("calendar_year", "fct_disruption", "start_date_key"),
            )
        )
    save(PACKAGE / "released.json", tag, files)
    notes = ROOT / "dist" / f"{tag}.md"
    rows = "\n".join(f"| `{f.name}` | {f.rows:,} |" for f in files)
    notes.write_text(NOTES.format(months=months, years=years, files=rows), encoding="utf-8")
    print(f"{out}: {sum(f.size for f in files):,} bytes")
    print(f"{sample}: {sum(f.stat().st_size for f in sample.iterdir()):,} bytes")
    print(
        f"gh release create {tag} --latest=false --title {tag} "
        f"--notes-file dist/{tag}.md dist/{tag}/*.parquet"
    )


if __name__ == "__main__":
    main(sys.argv[1], Path(sys.argv[2]))
