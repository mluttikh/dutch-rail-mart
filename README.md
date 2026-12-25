# Dutch rail mart

Every stop of every passenger train in the Netherlands, and the disruptions that passengers were
told about, as a [DuckDB](https://duckdb.org) star schema that you ask questions with
[Ibis](https://ibis-project.org).

**[See the tables on the website](https://mluttikh.github.io/dutch-rail-mart/)**

It is also a test. The tables are described with [varda](https://mluttikh.github.io/varda/), and
we build this to find out how well that works for a real case. What we found is in
[FINDINGS.md](FINDINGS.md).

**Status:** early. It has the trains and disruptions of 2024 and 2025.

## Use it

```bash
pip install https://github.com/mluttikh/dutch-rail-mart/releases/download/v0.4.0/dutch_rail_mart-0.4.0-py3-none-any.whl
```

```python
import dutch_rail_mart as rail

con = rail.connect("2025-10")  # an Ibis connection
stops = con.table("fct_train_stop", database="mart")
stops.arrival_delay.mean().execute()
```

Choose your months:

| | |
|---|---|
| `rail.connect()` | the last month there is |
| `rail.connect("2025-10")` | one month |
| `rail.connect("2025")` | a year |
| `rail.connect(["2024-12", "2025"])` | several |
| `rail.months()` | says which months there are |

A month is about 12 MB, and is downloaded once from
[this project's releases](https://github.com/mluttikh/dutch-rail-mart/releases). Each file is checked to be the
released one, and `rail.folder()` says where they are. After that you need no connection.

`rail.sample()` in place of `rail.connect()` never needs one. It has the same tables, with the trains
and disruptions of one ordinary day: Tuesday 28 October 2025.

[`examples/questions.py`](examples/questions.py) asks where trains are late, on which days, whether a
signal failure lasts longer than a broken train, and which stations suffer most.

### Without Python

`dutch-rail-mart get 2025` makes one DuckDB file of the months you name, for any tool that opens those.

The [releases](https://github.com/mluttikh/dutch-rail-mart/releases) named `data-…` have the tables as
Parquet files: one for each month of a fact, and one for each dimension. The row numbers of a
dimension never change, so months from different releases fit together, with the newest dimensions.

### Other months

Build them yourself, from January 2023 on:

```bash
dutch-rail-mart build 2025-09 2025-10     # writes dutch-rail.duckdb here
```

```python
con = rail.connect(path="dutch-rail.duckdb")
```

The row numbers in it are its own, so don't mix it with the released files.

That needs the source's files, about 40 MB for a month. The file of a whole year will do too. The site refuses downloads by Python at the
moment, so the command lists the files to download in a browser, and the folder for each.

## What to know before you count

- **A delay of 0 can be a train that was early.** The source doesn't tell the two apart.
- **A cancelled stop has no delay here.** The source writes 0, which would count as on time.
- **Buses that replace a train are in it too.** Filter on `vehicle` in `dim_train_type`.
- **One operator can have several names.** Since 14 December 2025 the source writes *Blauwnet A* or 154
  where it wrote *Blauwnet*. `operator_name` has what it writes. Count by `operator_group` to compare
  months. In there, *RRReis* is only the trains of Keolis: those of Arriva got that name later.
- **Times are Dutch local time,** so the night the clock goes back has one hour twice.
- **A station's changes are dated to a list,** and there are only five, from 2017 to 2023. Three codes
  moved to another station after that. Those change on the first day that a train stopped there.
- **These aren't the official figures.** You choose what "late" means.

## The tables

| Table | One row for each |
|---|---|
| `fct_train_stop` | station where a train was planned to stop |
| `fct_disruption` | disruption |
| `fct_disruption_station` | station that a disruption touched |
| `dim_date` · `dim_operator` · `dim_train_type` · `dim_cause` | day, operator, kind of train, cause |
| `dim_station` | version of a station: a new name gives a new row |

The database explains itself too: every table and column has a comment.

## What the words mean

Each table, and nearly every column, says which term of the
[Dutch Rail Vocabulary](https://mluttikh.github.io/dutch-rail-vocabulary/) it stands for. The lists of causes, station types
and vehicles come from there too, so the build stops at a cause that the vocabulary doesn't know. To count
causes, use the vocabulary to see what belongs together: *defecte trein* and *defecte treinen* are one cause there.

When there is a new release of the vocabulary:

```bash
varda bind pull rail                  # pin it, and say what changed
varda generate --out build
```

## Work on it

```bash
uv sync                               # or pip install -e . and the dev group
varda edit                            # change the tables in the browser
varda generate --out build            # write src/dutch_rail_mart/schema
pytest
```

`tables/` and `codes/` hold the model. varda writes everything in `src/dutch_rail_mart/schema`, so
nobody edits that by hand. `source.py` reads the files and `transform.py` shapes them. `load.py`,
`checks.py` and `parquet.py` work for any mart that varda describes.

### Release it

The tables come first, from a computer that has the source's files. This adds a month:

```bash
python scripts/make_release.py data-2026-01 ~/rail 2026-01
```

It writes the month's files, and the dimensions that got new rows. What there was keeps its row numbers and
its files, and a month that gives the same rows again changes nothing. A released file never changes, so
each time has a new tag. A new model needs every month again, with `--fresh --sample`.

A month that looks unlike all others is refused, with the reason. Often the source has changed. If the month
is right, as June 2025 was with its strikes, add `--as-it-is`.

The last line is the command that releases the files. Wait until all are there and one downloads. Then commit the list, and push a tag such as `v0.2.0`. The workflow
installs the package on empty computers, tries it there, and makes the release.

## The data

The data comes from [Rijden de Treinen](https://www.rijdendetreinen.nl/en/open-data), which makes it
from what NS publishes. The trains and the disruptions are under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), the stations under
[CC0](https://creativecommons.org/publicdomain/zero/1.0/). We changed it as described above:
cancelled stops have no delay, a few coordinates are repaired, and the rest is only shaped into
tables. `tests/data` holds a small part of the original files, unchanged.

The code is under the [MIT license](LICENSE).
