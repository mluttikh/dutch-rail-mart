"""Add months to the released tables, or make them again.

    python scripts/make_release.py TAG FILES MONTH...
    python scripts/make_release.py data-2025-12 ~/rail 2025-11 2025-12

FILES has the source's files, in the folders ``services``, ``disruptions`` and ``stations``. The
new and changed files go to ``dist/TAG``, and ``released.json`` lists all there are. The last line
says how to release them. That is done from the computer that has the source's files, since the
source refuses downloads by a program. The files come before a release of the package, whose list
names them.

A new month that looks unlike all others is refused, for the source may have changed. Look at it,
and if it is right, add ``--as-it-is``. A file without a column of the model is always refused.

``--fresh`` forgets what was released. A new model needs that, and then every month again.
``--sample`` also makes the day in the package again, from its month. A new model needs that too.
"""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

import duckdb

from dutch_rail_mart import guard, parquet, release
from dutch_rail_mart.schema.tables import metadata
from dutch_rail_mart.update import update

ROOT = Path(__file__).parent.parent
PACKAGE = ROOT / "src" / "dutch_rail_mart"

ABOUT = {
    "source": "Rijden de Treinen, https://www.rijdendetreinen.nl/en/open-data",
    "license": "CC BY 4.0, https://creativecommons.org/licenses/by/4.0/",
    "changes": "Shaped into tables; cancelled stops have no delay; a few coordinates repaired",
    "made_with": "https://github.com/mluttikh/dutch-rail-mart",
}
#: An ordinary day: 6.0% of the arrivals were late, and 6.1% in the whole month.
DAY = "2025-10-28"

NOTES = """\
Tables of [dutch-rail-mart](https://github.com/mluttikh/dutch-rail-mart) as Parquet files.
{what}

The Python package downloads what it needs by itself. Anything that reads Parquet can use them too.

The data comes from [Rijden de Treinen](https://www.rijdendetreinen.nl/en/open-data). The trains
and the disruptions are under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), the
stations under [CC0](https://creativecommons.org/publicdomain/zero/1.0/). We shaped it into tables,
gave cancelled stops no delay, and repaired a few coordinates.

[What the tables and columns mean](https://mluttikh.github.io/dutch-rail-mart/)
"""


def save(path: Path, files: list[parquet.File]) -> None:
    """Write a list of files."""
    lines = ",\n".join(f"  {json.dumps(f)}" for f in parquet.listed(files))
    path.write_text(f"[\n{lines}\n]\n", encoding="utf-8")


def sample(files: dict[parquet.File, Path], tag: str) -> None:
    """Cut the day out of its month."""
    out = PACKAGE / "sample"
    shutil.rmtree(out, ignore_errors=True)
    made = []
    with duckdb.connect() as con:
        release.show(con, {f: p for f, p in files.items() if f.part in (None, DAY[:7])})
        for table in metadata.sorted_tables:
            dates = [
                c.name for c in table.columns if c.name in ("service_date_key", "start_date_key")
            ]
            where = f"{dates[0]} = {DAY.replace('-', '')}" if dates else "true"
            part = DAY if dates else None
            made.append(
                parquet.write(con, table, out, tag=tag, about=ABOUT, part=part, where=where)
            )
    save(out / "files.json", made)


def main() -> None:
    """Write it all."""
    parser = argparse.ArgumentParser()
    parser.add_argument("tag")
    parser.add_argument("files", type=Path)
    parser.add_argument("months", nargs="+")
    parser.add_argument("--fresh", action="store_true")
    parser.add_argument("--sample", action="store_true")
    parser.add_argument("--as-it-is", action="store_true")
    args = parser.parse_args()
    listing = PACKAGE / "released.json"
    out = ROOT / "dist" / args.tag
    old = [] if args.fresh else release.listed(listing)
    if any(f.tag == args.tag for f in old):
        parser.error(f"{args.tag} is released already, and a released file never changes")
    shutil.rmtree(out, ignore_errors=True)
    # All of them, to compare the new ones with.
    there = release.fetch(old, say=print)
    needed = {f: p for f, p in there.items() if f.part is None or f.part in args.months}
    made = update(
        args.months, args.files, old=needed, out=out, tag=args.tag, about=ABOUT, say=print
    )
    again = {(f.table, f.part) for f in made}
    files = sorted(
        [f for f in old if (f.table, f.part) not in again] + made,
        key=lambda f: (f.table, f.part or ""),
    )
    new = [f for f in files if f.tag == args.tag]
    paths = {f: out / f.name if f in new else there[f] for f in files}
    if wrong := guard.unfit(paths):
        parser.exit(1, "\n".join([*wrong, "nothing is listed; make these months again too", ""]))
    odd = guard.strange(paths, release.months(new))
    print(*odd, sep="\n")
    if odd:
        print(*odd, sep="\n")
        if not args.as_it_is:
            parser.exit(1, "nothing is listed; if this is right, add --as-it-is\n")
    if args.sample:
        sample({f: paths[f] for f in made}, args.tag)
    if not new:
        print("nothing changed")
        return
    save(listing, files)
    parts = release.months(new)
    dimensions = ", ".join(f"`{f.table}`" for f in new if not f.part)
    what = [f"The trains and disruptions of {release.spans(parts)}."] if parts else []
    if dimensions:
        what.append(f"For every month until now: {dimensions}.")
    if len(new) < len(files):
        what.append("The other tables and months are in the releases before this one.")
    notes = ROOT / "dist" / f"{args.tag}.md"
    notes.write_text(NOTES.format(what=" ".join(what)), encoding="utf-8")
    print(f"{len(new)} files, {sum(f.size for f in new) / 1e6:.0f} MB; {len(files)} in the list")
    print(
        f"gh release create {args.tag} --latest=false --title {args.tag} "
        f"--notes-file dist/{args.tag}.md dist/{args.tag}/*.parquet"
    )


if __name__ == "__main__":
    main()
