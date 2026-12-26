# Findings

What building this told us about varda, about the data, and about the other tools. A workaround in
this package isn't finished until it is written down here.

## varda

| | What happened | What we did here | What varda could do |
|---|---|---|---|
| V1 | A check that found nothing still returned a row with 0 | Nothing | Fixed in [#121](https://github.com/mluttikh/varda/pull/121) |
| V2 | Two messages about a bridge sent us in a circle | Made it a fact | Fixed in the same pull request |
| V3 | Nothing loads the tables | `load.py`, which reads only `tables.py` | Nothing: varda defines the tables, and filling them is up to the project. Its tutorial points to our `load.py` as an example |
| V4 | Nothing runs the checks | `checks.py`, which also reads the claim above each query | Nothing, for the same reason |
| V5 | A fact can't have a second key, such as one stop per train per station: `alternate_keys` is for a dimension | A test, until varda 0.7 | Fixed in 0.7.0 ([#128](https://github.com/mluttikh/varda/pull/128)): the key is in `train_stop.yaml`, and `assertions.sql` checks it |
| V6 | DuckDB takes a text of any length for `VARCHAR(8)`, and no check says so | The loader looked, until varda 0.7 | Fixed in 0.7.0 ([#129](https://github.com/mluttikh/varda/pull/129)): `assertions.sql` finds a text that is too long |
| V7 | A file `mart.duckdb` can't hold the schema `mart`. The documentation warns, and we did it anyway | Another name, and a message | Say it in the DDL file too, or choose another default schema |
| V8 | No claim says how many rows there should be | The build compares with the source | Perhaps nothing: only the load knows |
| V9 | The website doesn't say how to get the data | The README | A place for it on the home page |
| V10 | `varda init` can't know that the output belongs in a package, so we wrote six lines of `output:` | Six lines | One setting for the folder of all generated files |
| V11 | With `bindings` moved by `output:`, the workflow that varda made publishes a website without `bindings.json`, and says nothing. termloom then can't find the tables | Didn't move it | Fixed in 0.7.0 ([#127](https://github.com/mluttikh/varda/pull/127)): `varda site` writes it beside the website too |
| V12 | `varda bind suggest` found nothing for `arrival_delay` and `train_number`, though the vocabulary has *Arrival delay* and *Train number*. For a column it only looks at properties, and this vocabulary has terms | Wrote them by hand | Fixed in [#122](https://github.com/mluttikh/varda/pull/122). It now proposes 15 of our 29 columns' meanings as we wrote them; that was 3 |
| V13 | One term can't have two code lists. The causes and their nine groups are codes of terms below *Cause*, in two systems | Wrote the second list by hand, until varda 0.6.1 could make it | Fixed in [#122](https://github.com/mluttikh/varda/pull/122) |
| V14 | With codes in two systems, the message explains a setting and not the option `--system` | Read the documentation | Fixed in [#122](https://github.com/mluttikh/varda/pull/122) |
| V15 | A code list that is already there can't take its terms over: "there already is a code list" | Moved it away and made it again | The message in [#122](https://github.com/mluttikh/varda/pull/122) says how: `--name` with the list's name |
| V16 | Pinning a digest made on this computer replaced the one of release 0.1.0, because both say 0.1.0 | Pulled the release again | Fixed in 0.7.0 ([#127](https://github.com/mluttikh/varda/pull/127)): the pull refuses it, unless you add `--replace` |
| V17 | A fair proposal can be wrong: `service_number` got *Train number*, because the vocabulary had "service number" as another name for it. In this data it is the source's own number for one train on one day | Kept our own meaning, and had the name taken out of the vocabulary | Nothing: the reason with the proposal shows it |
| V18 | To ship the tables as files, we wrote a third file that knows nothing but `tables.py`: `parquet.py` | Beside `load.py` and `checks.py` | Nothing, as with V3 and V4 |
| V19 | Whose data it is, and under which license, has no place in the model. The website names the source only because we put it in the description, and the license is nowhere on it | Wrote it in the README, in each file and in the release's notes | Fixed in 0.7.0 ([#130](https://github.com/mluttikh/varda/pull/130)): `license` and `sources` in `varda.yaml`, shown on every page and in `bindings.json` |
| V20 | We wrote `geo:lat` for a latitude. varda knows `geo` as GeoSPARQL, which has no `lat`, and `varda check --strict` was silent. We saw it in a comment in the database, one release later | `schema:latitude` | Fixed in 0.7.0 ([#127](https://github.com/mluttikh/varda/pull/127)): warning `V912`, for twelve vocabularies |
| V21 | A mart grows, and nothing in the model says how a dimension keeps its keys. Our loader numbered the rows anew each time, so a file from last month would have pointed to the wrong stations, without a message | `load(known=)`: what is known keeps its key, and new rows get the next | Nothing, as with V3: the code that fills a mart has to do this |
| V22 | A fact is one table in the model and a file for each month outside it. Views over the files work, and the comments fit on them. Only the primary keys are gone. varda's check on the comments finds none, because it only looks at tables | `parquet.show`, and the checks run on tables | The same as V18, and look at views too |
| V23 | The source's 36 names for 16 operators need a translation to our codes. A code list says what a code *means*, but not which words in a source stand for it. So this knowledge about the data is hidden in Python | `OPERATORS` in `transform.py`, and a test that it has every code | Words of a source beside each code, from which a loader and the documentation can read |
| V24 | A new column in one dimension, for all 24 months: `varda check` and `varda generate` needed nothing from us. Of the 77 released files, one of 1.2 KB is new | The loader works out the column for the names of earlier months too | Nothing |
| V25 | A code that isn't in its list gives "dim_cause: cause_name_nl holds a code of CauseCode: ('drone bij het spoor', 1)". That is the claim, so it reads as if holding a code is wrong. It doesn't say what to do | Nothing | Fixed in 0.6.2 ([#125](https://github.com/mluttikh/varda/pull/125)): the check says what to do |
| V26 | The vocabulary gave *Bus* the name *Replacement bus*. The code list kept the old name, and `varda bind enums` said that "the code lists have what the vocabulary has". The website shows both names on one page | Nothing | Fixed in 0.6.2: the name follows its term, and `varda bind enums` shows a name that differs |
| V27 | A code went out of the vocabulary. The pull says so, and `varda check` has no errors, which is right for the model. But loaded data still has the code | The build stops at it | Fixed in 0.6.2: the pull says that rows loaded before can still hold the code |
| V28 | `varda bind fix` lists two terms that it left alone, and ends with "nothing names a retired term it can follow" | Nothing | Fixed in 0.6.2 |
| V29 | Delays in seconds, or a month with half of its trains, passed every check. A model says what a value may be, not what a month usually is | A maximum in `varda.yaml`, and `guard.py`, which compares a new month with the others | First see what `guard.py` finds in real months |
| V30 | A new column in a fact makes every released file of it unfit, and nothing said so until somebody opened them | `guard.py` compares each file with the model before it is listed, and `connect(path=)` says what an older database lacks | The same as V3 |
| V31 | A row of `DisruptionStation` says that a disruption affects a station. That is a relation, but `means:` of a table only takes a kind of thing (V902). So these rows can't get into the RDF | A few lines of R2RML by hand, only for a test | Fixed in 0.8.0: `means:` of a table can be a relation, and varda finds both ends in the grain |
| V32 | A train service is a thing, but it has no table: only its number, in each stop. So nothing can say that a stop is part of it. And its operator and train type are columns of the stop, though they belong to the service. varda sees that: V903 warns when *run by* is on the stop | A few lines of R2RML by hand, only for a test | Fixed in 0.8.0: `determines:` at the number lists what is the same in every row with it, and varda checks that. With `means:` a relation, the number is a thing of its own in the RDF. All 397,756 statements about one day are the same as with the lines by hand |

V31 and V32 came from connecting the tables to the classes of the vocabulary. The rest went well: 18 meanings were changed to,
or got, a class or a property, with 0 errors and 0 warnings. The tables use
them since release 0.5.0 of the vocabulary. In all 24 months, 44 million stops, each train service has one operator,
one train type and one date.

## The data

| | What it is | What we do |
|---|---|---|
| D1 | A cancelled stop has a delay of 0. In October 2025 that is 98,215 arrivals | No delay |
| D2 | `Service:Maximum delay` isn't the largest delay of the service. It differs from row to row | Left out |
| D3 | A train number can change along the way, for 1,059 services in a month | It belongs to the stop |
| D4 | The group of a cause is that of the *statistical* cause, not of the one passengers were told | Two roles for one dimension |
| D5 | Two English causes each stand for more than one Dutch cause | Dutch is the key |
| D6 | In the list of 2017, 12 stations have a coordinate without its decimal point | Taken from the next list |
| D7 | 24 stations are in no list. Most are German, and a few are metro or bus stops | Named after their stops |
| D8 | Codes move to another station. Three did between two lists: `ALESS` was Alessandria and is Bologna Centrale. Three more did without any list: `LRW` was Rathenow and is Berlin-Lichtenberg, `OETZ` was Ötztal and is Verona, `LAND` was Landeck and is Venice. Until data release `data-2025-12-3`, 303 stops were at the wrong one | The last three are in `SINCE`. A stop with another name than we know stops the build |
| D9 | Before 2023 there are only files for a whole year | A year file will do for any of its months. For October 2025 both give the same rows |
| D10 | The site refuses downloads by Python | The message names the files to download by hand. Our own release has them |
| D11 | From 14 December 2025 one operator has several names: four days of numbers, such as 154, and then new names, such as *Blauwnet A*. The same train number at the same station shows which belong together | Kept as written, with one name that stays the same beside it: `operator_group` |
| D12 | *Metro ipv trein* is a kind of train in the files. We took all that isn't a bus or taxi for a train, so a metro would have counted as one | A term and a code for metro. The build stops at anything else that runs "ipv trein", in place of a train |
| D13 | A year file isn't in the order of the days: some rows of January come much later | Each month is read from the whole file |
| D14 | A name that looks alike can be something else. *RRReis A* was called *Arriva* before, not *RRReis*: together they would make RRReis four times as large in a day. *Rnet* is two buses on the line of *Eurobahn* | Grouped by the trains, not by the word. *Rnet* has no group |
| D15 | Four trains of *Breng* ran in Leeuwarden and Rotterdam, where it never was. It is 22 stops in two years | Nothing |
| D16 | Five stations have another name in the trains' files than in the last list, such as *Brussel-Zuid* since 7 December 2024 for *Brussel-Zuid Midi*. It is the same place | Kept the name of the list, and wrote the others down in `SPELLINGS` |
| D17 | In June 2025, 12.4% of the arrivals were cancelled, against 3.5% to 6.4% in all other months | Right: there were strikes. `make_release.py` would ask, and take it with `--as-it-is` |

D1 matters most. With cancelled trains and buses counted as on time, 11.7% of the arrivals in Breda
were late. Without them it is 13.4%. **No check of the model could have told us.**

## Other tools

| | What happened | What we do |
|---|---|---|
| T1 | Ibis 12.0 can't open a table with DuckDB 2.0 | `duckdb<2` |
| T2 | Loading through SQLAlchemy takes 2 seconds for 50,000 rows. From Polars, DuckDB takes 2 million in a tenth of one | SQLAlchemy only describes the tables |
| T3 | GitHub remembers for a minute or so that a file wasn't there. Whoever asks for a file before its release is public gets 404 for a while after it | Download from a new release before the package names it, and wait if that gives 404 |
