# Dutch rail mart

Every stop of every passenger train in the Netherlands, and the disruptions that passengers were
told about, as a [DuckDB](https://duckdb.org) star schema that you ask questions with
[Ibis](https://ibis-project.org).

**[See the tables on the website](https://mluttikh.github.io/dutch-rail-mart/)**

It is also a test. The tables are described with [varda](https://mluttikh.github.io/varda/), and
we build this to find out how well that works for a real case. What we found is in
[FINDINGS.md](FINDINGS.md).

**Status:** early. It has the trains of October 2025, and the disruptions of that year.

## Use it

```bash
pip install https://github.com/mluttikh/dutch-rail-mart/releases/download/v0.1.0/dutch_rail_mart-0.1.0-py3-none-any.whl
```

```python
import dutch_rail_mart as rail

con = rail.connect()  # an Ibis connection, read-only
stops = con.table("fct_train_stop", database="mart")
stops.arrival_delay.mean().execute()
```

The first `connect()` downloads 13 MB from [this project's releases](https://github.com/mluttikh/dutch-rail-mart/releases),
checks that each file is the released one, and makes a database of 43 MB. `rail.folder()` says where.
After that it needs no connection.

`rail.sample()` in place of `rail.connect()` never needs one. It has the same tables, with the trains
and disruptions of one ordinary day: Tuesday 28 October 2025.

[`examples/questions.py`](examples/questions.py) asks where trains are late, on which days, whether a
signal failure lasts longer than a broken train, and which stations suffer most.

### Without Python

The [releases](https://github.com/mluttikh/dutch-rail-mart/releases) named `data-…` have the tables as
Parquet files, for any tool that reads those.

### Other months

Build them yourself, from January 2023 on:

```bash
dutch-rail-mart build 2025-09 2025-10     # writes dutch-rail.duckdb here
```

```python
con = rail.connect("dutch-rail.duckdb")
```

That needs the source's files, about 40 MB for a month. The site refuses downloads by Python at the
moment, so the command lists the files to download in a browser, and the folder for each.

## What to know before you count

- **A delay of 0 can be a train that was early.** The source doesn't tell the two apart.
- **A cancelled stop has no delay here.** The source writes 0, which would count as on time.
- **Buses that replace a train are in it too.** Filter on `vehicle` in `dim_train_type`.
- **Times are Dutch local time,** so the night the clock goes back has one hour twice.
- **A station's changes are dated to a list,** and there are only five, from 2017 to 2023.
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

The tables come first, from a computer that has the source's files. A new model or new rows need a
new tag, because a released file never changes:

```bash
dutch-rail-mart build 2025-10
python scripts/make_release.py data-2025-10 dutch-rail.duckdb
```

That writes the files, the list with their fingerprints and the sample, and prints the command that
releases the files. Then commit the list and the sample, and push a tag such as `v0.1.0`. The workflow
installs the package on empty computers, tries it there, and makes the release.

## The data

The data comes from [Rijden de Treinen](https://www.rijdendetreinen.nl/en/open-data), which makes it
from what NS publishes. The trains and the disruptions are under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), the stations under
[CC0](https://creativecommons.org/publicdomain/zero/1.0/). We changed it as described above:
cancelled stops have no delay, a few coordinates are repaired, and the rest is only shaped into
tables. `tests/data` holds a small part of the original files, unchanged.

The code is under the [MIT license](LICENSE).
