"""The whole way, from a sample of the source's own files to an answer."""

from __future__ import annotations

import csv
import gzip
import re
import shutil
import urllib.error
import warnings
from datetime import UTC, date, datetime
from email.message import Message
from pathlib import Path

import duckdb
import polars as pl
import pytest

import dutch_rail_mart as rail
from dutch_rail_mart import checks, guard, parquet, release, source, transform
from dutch_rail_mart.__main__ import main
from dutch_rail_mart.build import empty as make_tables
from dutch_rail_mart.load import LoadError, load
from dutch_rail_mart.schema.tables import OperatorCode, metadata
from dutch_rail_mart.update import update

DATA = Path(__file__).parent / "data"
MONTH = ("2025-10",)


@pytest.fixture(scope="session")
def path(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return rail.build(MONTH, tmp_path_factory.mktemp("mart") / "rail.duckdb", DATA)


@pytest.fixture
def ask(path: Path):
    with duckdb.connect(str(path), read_only=True) as con:
        yield lambda sql: con.execute(sql).fetchall()


@pytest.fixture
def files(tmp_path: Path) -> Path:
    """Give a copy of the sample, to break."""
    return Path(shutil.copytree(DATA, tmp_path / "files"))


@pytest.fixture
def frames() -> dict[str, pl.DataFrame]:
    return transform.frames(source.read(MONTH, DATA))


@pytest.fixture
def empty():
    """Give the mart's tables with nothing in them."""
    with duckdb.connect() as con:
        make_tables(con)
        yield con


def change(file: Path, old: str, new: str) -> None:
    text = file.read_text(encoding="utf-8")
    assert old in text
    file.write_text(text.replace(old, new), encoding="utf-8")


def test_ibis_opens_it(path: Path) -> None:
    con = rail.connect(path=path)
    assert set(con.list_tables(database="mart")) == {t.name for t in metadata.tables.values()}
    stops = con.table("fct_train_stop", database="mart")
    rows = pl.read_csv(DATA / "services/services-2025-10.csv.gz").height
    assert stops.count().execute() == rows


def test_a_cancelled_stop_has_no_delay(ask) -> None:
    """The source writes 0, and 0 would count as on time."""
    rows = ask(
        "SELECT arrival_cancelled, count(*), count(arrival_delay) FROM mart.fct_train_stop "
        "GROUP BY ALL ORDER BY ALL"
    )
    (_, ran, delays), (_, cancelled, none), (_, starts, nothing) = rows
    assert ran == delays > 0
    assert cancelled > 0 == none
    assert starts > 0 == nothing


def test_the_night_the_clock_goes_back_is_in_local_time(ask) -> None:
    ((n,),) = ask(
        "SELECT count(*) FROM mart.fct_train_stop WHERE planned_departure "
        "BETWEEN '2025-10-26 02:00' AND '2025-10-26 02:59'"
    )
    assert n > 0


def test_a_train_stops_once_at_a_station(ask) -> None:
    """The model has no way to say that a fact has a second key, so this says it."""
    assert not ask(
        "SELECT service_number FROM mart.fct_train_stop "
        "GROUP BY service_number, station_key HAVING count(*) > 1"
    )


def test_a_station_keeps_its_old_name(ask) -> None:
    assert ask(
        "SELECT station_name, valid_from, valid_to, is_current FROM mart.dim_station "
        "WHERE station_code = 'AMF' ORDER BY valid_from"
    ) == [
        ("Amersfoort", datetime(1900, 1, 1), datetime(2020, 1, 1), False),
        ("Amersfoort Centraal", datetime(2020, 1, 1), None, True),
    ]


def test_a_coordinate_without_its_point_comes_from_the_next_list(ask) -> None:
    """The list of 2017 has 4977 for Abcoude's longitude."""
    ((longitude,),) = ask("SELECT longitude FROM mart.dim_station WHERE station_code = 'AC'")
    assert 4.97 < float(longitude) < 4.98


def test_a_station_in_no_list_has_the_name_from_its_stops(ask) -> None:
    assert ask(
        "SELECT station_name, station_type, country_code FROM mart.dim_station "
        "WHERE station_code = 'EHMO'"
    ) == [("Mehrhoog", None, None)]


def test_a_bus_is_no_train(ask) -> None:
    found = dict(ask("SELECT train_type_name, vehicle FROM mart.dim_train_type"))
    assert found["Taxibus ipv trein"] == "TAXI"
    assert found["Stopbus ipv trein"] == "BUS"
    assert found["Sprinter"] == "TRAIN"


def test_the_group_is_that_of_the_cause_to_count_by(ask) -> None:
    """Passengers were told "an earlier disruption", which says nothing about what happened."""
    rows = ask(
        "SELECT told.cause_name, counted.cause_name, counted.cause_group "
        "FROM mart.fct_disruption AS d "
        "JOIN mart.dim_cause AS told ON told.cause_key = d.cause_key "
        "JOIN mart.dim_cause AS counted ON counted.cause_key = d.statistical_cause_key "
        "WHERE d.cause_key <> d.statistical_cause_key"
    )
    assert "an earlier disruption" in {told for told, _, _ in rows}
    assert len({group for _, _, group in rows}) > 1


def test_the_database_explains_itself(ask) -> None:
    ((comment,),) = ask(
        "SELECT comment FROM duckdb_columns() "
        "WHERE table_name = 'fct_train_stop' AND column_name = 'arrival_delay'"
    )
    assert "0 for a train that is early" in comment


# --- when something is wrong ------------------------------------------------


def test_a_renamed_column_is_named(files: Path, tmp_path: Path) -> None:
    change(files / "disruptions/disruptions-2025.csv", "statistical_cause_nl", "stat_cause_nl")
    with pytest.raises(rail.SourceError, match="has no column statistical_cause_nl; it has rdt_id"):
        rail.build(MONTH, tmp_path / "rail.duckdb", files)


@pytest.mark.parametrize(
    ("month", "said"),
    [
        ("2019-10", "the source has months from 2023-01"),
        ("october", "october isn't a month; write it as 2025-10"),
        ("2025-13", "2025-13 isn't a month"),
    ],
)
def test_a_month_that_cannot_be_is_refused_before_any_download(month, said, capsys) -> None:
    assert main(["build", month]) == 1
    assert said in capsys.readouterr().err


def test_a_refused_download_names_every_missing_file(files: Path, monkeypatch) -> None:
    (files / "stations/stations-2023-09.csv").unlink()
    (files / "disruptions/disruptions-2025.csv").unlink()

    def refuse(url: str, timeout: int):
        raise urllib.error.HTTPError(url, 403, "Forbidden", Message(), None)

    monkeypatch.setattr("urllib.request.urlopen", refuse)
    with pytest.raises(rail.SourceError) as error:
        source.read(MONTH, files)
    said = str(error.value)
    assert "HTTP Error 403" in said
    assert f"{source.BASE}/disruptions/disruptions-2025.csv\n    -> {files / 'disruptions'}" in said
    assert f"{source.BASE}/stations/stations-2023-09.csv" in said
    assert "stations-2022-01" not in said
    assert not list(files.rglob("*.part"))


@pytest.mark.parametrize("cause", ["bijen in het seinhuis", "bijen " * 20])
def test_a_cause_that_the_vocabulary_lacks_is_named(
    files: Path, tmp_path: Path, cause: str
) -> None:
    path = files / "disruptions/disruptions-2025.csv"
    path.write_text(
        path.read_text(encoding="utf-8").replace("seinstoring", cause), encoding="utf-8"
    )
    with pytest.raises(
        rail.BuildError, match=r"only codes of CauseCode: .*add it to the list"
    ) as error:
        rail.build(MONTH, tmp_path / "rail.duckdb", files)
    assert cause.strip() in str(error.value)


def test_a_cause_in_two_groups_is_refused(files: Path) -> None:
    read = source.read(MONTH, files)
    first = read.disruptions.head(1).with_columns(cause_group=pl.lit("weather"))
    with pytest.raises(rail.DataError, match="more than one group"):
        transform.causes(pl.concat([read.disruptions, first]))


def test_what_the_model_refuses_leaves_the_old_database(
    files: Path, tmp_path: Path, capsys
) -> None:
    target = tmp_path / "rail.duckdb"
    rail.build(MONTH, target, files)
    before = target.read_bytes()
    for name in ("2022-01", "2023-09"):
        change(files / f"stations/stations-{name}.csv", ",megastation,", ",gigastation,")
    assert main(["build", "2025-10", "--path", str(target), "--files", str(files)]) == 1
    said = capsys.readouterr().err
    assert "dim_station: station_type holds only codes of StationTypeCode: ('gigastation'" in said
    assert target.read_bytes() == before
    assert {p.name for p in tmp_path.iterdir()} == {"files", "rail.duckdb"}


def services(files: Path, column: str, new) -> None:
    """Give every row of the trains' file another value in a column."""
    path = files / "services/services-2025-10.csv.gz"
    head, *lines = csv.reader(gzip.decompress(path.read_bytes()).decode().splitlines())
    at = head.index(column)
    lines = [[*line[:at], new(line[at]), *line[at + 1 :]] for line in lines]
    text = "\n".join(",".join(f'"{c}"' if "," in c else c for c in line) for line in [head, *lines])
    path.write_bytes(gzip.compress(f"{text}\n".encode()))


@pytest.mark.parametrize(
    ("column", "new", "said"),
    [
        ("Stop:Arrival cancelled", str.capitalize, "has 'False', where we know values such as"),
        ("Service:Date", lambda d: "-".join(reversed(d.split("-"))), "such as '2025-10-28'"),
        ("Stop:Arrival time", lambda t: t[:19], r"such as '2025-10-28T09:30:00\+01:00'"),
    ],
)
def test_a_value_in_another_form_is_named(files: Path, column, new, said) -> None:
    services(files, column, new)
    with pytest.raises(rail.SourceError, match=f"{column} has .*") as error:
        source.read(MONTH, files)
    assert re.search(said, str(error.value))


def test_the_clock_is_that_of_the_station_in_any_zone(frames, files: Path) -> None:
    def utc(time: str) -> str:
        return datetime.fromisoformat(time).astimezone(UTC).isoformat() if time else ""

    services(files, "Stop:Arrival time", utc)
    again = transform.frames(source.read(MONTH, files))["fct_train_stop"]
    assert again["planned_arrival"].equals(frames["fct_train_stop"]["planned_arrival"])


def test_delays_in_seconds_are_refused(files: Path, tmp_path: Path) -> None:
    services(files, "Stop:Arrival delay", lambda d: str(int(d) * 60 * 10) if d else "")
    with pytest.raises(rail.BuildError, match="arrival_delay lies between 0 and 2000"):
        rail.build(MONTH, tmp_path / "rail.duckdb", files)


def test_a_station_with_another_name_is_refused(files: Path) -> None:
    services(files, "Stop:Station name", lambda n: "Breda Centraal" if n == "Breda" else n)
    with pytest.raises(
        rail.DataError, match="BD is Breda, but Breda Centraal in the trains' files"
    ):
        transform.frames(source.read(MONTH, files))


def test_a_code_can_move_to_another_station() -> None:
    lists = dict(source.read(MONTH, DATA).stations)
    first = min(lists)
    landeck = {
        "station_code": "LAND", "station_name": "Landeck", "station_type": "stoptreinstation",
        "country_code": "A", "latitude": "47.14824", "longitude": "10.57839",
    }  # fmt: skip
    lists[first] = pl.concat([lists[first], pl.DataFrame([landeck])])

    def stop(code: str, name: str, day: str) -> pl.DataFrame:
        return pl.DataFrame({"station": [code], "station_name": [name], "service_date": [day]})

    found = transform.stations(lists, stop("LAND", "Landeck-Zams", "2025-02-14"))
    versions = found.filter(pl.col("station_code") == "LAND").select(
        "station_name", "country_code", "valid_to", "latitude"
    )
    assert [(n, c, to) for n, c, to, _ in versions.iter_rows()][-2:] == [
        ("Landeck", "A", datetime(2025, 2, 19)),
        ("Venezia Santa Lucia", "I", None),
    ]
    assert versions["latitude"].to_list()[-1] is None  # that of Landeck would be wrong
    transform.stations(lists, stop("LAND", "Venezia Santa Lucia", "2025-02-19"))
    # A list may come later than the name in it, so the next name is right too. The old one isn't.
    transform.stations(lists, stop("AMF", "Amersfoort Centraal", "2019-12-31"))
    with pytest.raises(rail.DataError, match="AMF is Amersfoort Centraal, but Amersfoort in the"):
        transform.stations(lists, stop("AMF", "Amersfoort", "2025-02-19"))
    # A station in no list has the name it got first.
    known = transform.stations(lists, stop("EHMO", "Mehrhoog", "2025-01-01"))
    with pytest.raises(rail.DataError, match="EHMO is Mehrhoog, but Rees in the trains' files"):
        transform.stations(lists, stop("EHMO", "Rees", "2025-02-01"), known)


def test_an_older_database_says_what_it_lacks(path: Path, tmp_path: Path) -> None:
    older = Path(shutil.copy(path, tmp_path / "older.duckdb"))
    with duckdb.connect(str(older)) as con:
        con.execute("ALTER TABLE mart.dim_operator DROP COLUMN operator_group")
    with pytest.warns(UserWarning, match="dim_operator lacks operator_group. Make it again"):
        con = rail.connect(path=older)
    assert con.table("dim_operator", database="mart").count().execute()
    with warnings.catch_warnings():
        warnings.simplefilter("error", UserWarning)
        rail.connect(path=path)


def test_a_file_named_after_the_schema_is_refused(tmp_path: Path) -> None:
    with pytest.raises(rail.BuildError, match="call the file something else"):
        rail.build(MONTH, tmp_path / "mart.duckdb", DATA)


# --- the released tables ----------------------------------------------------


@pytest.fixture
def released(path: Path, tmp_path: Path, monkeypatch) -> list[parquet.File]:
    """Release the small mart from a folder, to a computer that has nothing yet."""
    there = tmp_path / "there" / "data-1"
    with duckdb.connect(str(path), read_only=True) as con:
        made = [
            parquet.write(con, t, there, tag="data-1", about={"it's": "a test"}, part=part)
            for t in metadata.sorted_tables
            for part in [None if t.info["role"] == "DIMENSION" else "2025-10"]
        ]
    monkeypatch.setattr(release, "BASE", (tmp_path / "there").as_uri())
    monkeypatch.setattr(release, "listed", lambda *_: made)
    monkeypatch.setattr(release, "folder", lambda: tmp_path / "here")
    return made


def rows(con: duckdb.DuckDBPyConnection, table: str) -> list[tuple]:
    return sorted(con.execute(f'SELECT * FROM mart."{table}"').fetchall(), key=str)


def test_the_released_tables_are_the_built_ones(path: Path, released, tmp_path: Path) -> None:
    shown = rail.connect()
    made = tmp_path / "made.duckdb"
    assert main(["get", "2025", "--path", str(made)]) == 0
    with duckdb.connect(str(path), read_only=True) as built, duckdb.connect(str(made)) as got:
        for table in metadata.tables.values():
            expected = rows(built, table.name)
            assert expected == rows(shown.con, table.name) == rows(got, table.name)
        for con, kind in ((got, "tables"), (shown.con, "views")):
            ((comments,),) = con.execute(
                f"SELECT count(*) FROM duckdb_{kind}() WHERE schema_name = 'mart' AND comment <> ''"
            ).fetchall()
            assert comments == len(metadata.tables)
    ((comment,),) = shown.con.execute(
        "SELECT comment FROM duckdb_columns() "
        "WHERE table_name = 'fct_train_stop' AND column_name = 'arrival_delay'"
    ).fetchall()
    assert "0 for a train that is early" in comment


def test_it_downloads_once(released, monkeypatch, capsys) -> None:
    rail.connect("2025-10")
    assert "downloading" in capsys.readouterr().err
    monkeypatch.setattr("urllib.request.urlopen", None)
    rail.connect("2025-10")
    assert not capsys.readouterr().err


def test_files_that_are_here_need_no_connection(released, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("urllib.request.urlopen", None)
    assert rail.connect(files=tmp_path / "there" / "data-1").list_tables(database="mart")


def test_without_a_connection_it_says_what_works(released, monkeypatch, capsys) -> None:
    def refuse(url: str, timeout: int):
        raise urllib.error.URLError("no route to host")

    monkeypatch.setattr("urllib.request.urlopen", refuse)
    assert main(["get"]) == 1
    said = capsys.readouterr().err
    assert "no route to host" in said
    assert "sample() works" in said
    assert all(release.url(f) in said for f in released)


@pytest.mark.parametrize("how", ["cut short", "changed"])
def test_a_file_that_is_not_the_released_one_is_refused(released, tmp_path: Path, how) -> None:
    last = released[-1]
    file = tmp_path / "there" / "data-1" / last.name
    data = file.read_bytes()
    file.write_bytes(data[:-1] if how == "cut short" else data[:-1] + b"?")
    with pytest.raises(rail.DownloadError, match="didn't arrive as it was released"):
        rail.connect()
    here = tmp_path / "here"
    # What did arrive stays, for the next try.
    assert {p.name for p in here.rglob("*") if p.is_file()} == {f.name for f in released[:-1]}
    with pytest.raises(rail.FileError, match="isn't the file it should be"):
        rail.connect(files=tmp_path / "there" / "data-1")
    file.write_bytes(data)
    rail.connect()


def test_you_get_the_months_you_ask_for() -> None:
    def names(want) -> list[str]:
        return [f.name for f in release.select(files, want)]

    files = [
        parquet.File(f"{t}-{m}", t, m, "data-1", 1, 1, "")
        for t in ("a", "b")
        for m in ("2024-11", "2024-12", "2025-01", "2025-03")
    ] + [parquet.File("dim", "dim", None, "data-1", 1, 1, "")]
    assert names(None) == ["a-2025-03", "b-2025-03", "dim"]
    assert names("2024") == ["a-2024-11", "a-2024-12", "b-2024-11", "b-2024-12", "dim"]
    assert names(["2024-12", "2025"]) == [n for n in names(["2024", "2025"]) if "-11" not in n]
    with pytest.raises(rail.MonthError, match=r"have 2024-11 to 2025-01, 2025-03$"):
        names("2025-02")
    with pytest.raises(rail.MonthError, match="isn't a month or a year"):
        names("rail.duckdb")
    with pytest.raises(rail.MonthError, match="at least one"):
        names([])


# --- a month more -----------------------------------------------------------


@pytest.fixture
def two(files: Path) -> Path:
    """Give the source's files for two months in one file for the year. November is made up."""
    october = files / "services/services-2025-10.csv.gz"
    text = gzip.decompress(october.read_bytes()).decode()
    head, *lines = text.splitlines()
    november = [
        re.sub(r"^(\d+)", r"9\1", line).replace("2025-10-", "2025-11-")
        for line in lines
        if "2025-10-31" not in line
    ]
    number = head.split(",").index("Stop:RDT-ID")
    for i, line in enumerate(november):
        cells = next(csv.reader([line]))
        cells[number] = str(2_000_000_000 + i)
        cells[2] = "Aardbeientrein" if cells[2] == "Sprinter" else cells[2]
        november[i] = ",".join(f'"{c}"' if "," in c else c for c in cells)
    year = "\n".join([head, *lines, *november]) + "\n"
    (files / "services/services-2025.csv.gz").write_bytes(gzip.compress(year.encode()))
    october.unlink()
    return files


def updated(months, files: Path, out: Path, old=None, tag="data-1") -> dict[parquet.File, Path]:
    made = update(months, files, old=old or {}, out=out, tag=tag, about={"by": "test"})
    paths = {f: out / f.name for f in made if f.tag == tag}
    return {**paths, **{f: p for f, p in (old or {}).items() if f in made}}


def test_a_month_more_leaves_what_there_is(two: Path, tmp_path: Path) -> None:
    first = updated(["2025-10"], two, tmp_path / "1")
    dims = {f: p for f, p in first.items() if f.part is None}
    second = updated(["2025-11"], two, tmp_path / "2", dims, "data-2")
    kinds = {
        f.tag: dict(duckdb.execute(f"SELECT train_type_name, train_type_key FROM '{p}'").fetchall())
        for f, p in [*first.items(), *second.items()]
        if f.table == "dim_train_type"
    }
    # A in the alphabet, but it came last. So the stops of October still say what they said.
    assert kinds["data-2"].pop("Aardbeientrein") == max(kinds["data-1"].values()) + 1
    assert kinds["data-2"] == kinds["data-1"]
    # The dimension without news stays the file that was released.
    assert {f.tag for f in second if f.table == "dim_operator"} == {"data-1"}
    # Together they are what two months at once give.
    at_once = rail.build(["2025-10", "2025-11"], tmp_path / "both.duckdb", two)
    question = (
        "SELECT stop_number, station_code, station_name, train_type_name, operator_name, "
        "arrival_delay FROM mart.fct_train_stop JOIN mart.dim_station USING (station_key) "
        "JOIN mart.dim_train_type USING (train_type_key) "
        "JOIN mart.dim_operator USING (operator_key) ORDER BY ALL"
    )
    facts = {f: p for f, p in first.items() if f.part}
    with duckdb.connect() as con, duckdb.connect(str(at_once)) as both:
        release.show(con, {**facts, **second})
        assert con.execute(question).fetchall() == both.execute(question).fetchall()


def test_the_same_month_again_changes_nothing(two: Path, tmp_path: Path) -> None:
    first = updated(["2025-10", "2025-11"], two, tmp_path / "1")
    old = {f: p for f, p in first.items() if f.part != "2025-11"}
    again = update(["2025-10"], two, old=old, out=tmp_path / "2", tag="data-2", about={"by": "me"})
    assert set(again) == set(old)
    assert not list((tmp_path / "2").iterdir())


def test_a_new_column_in_a_dimension_leaves_the_facts(two: Path, tmp_path: Path) -> None:
    """The operators as they were released before they had a group: only their file changes."""
    old = updated(["2025-10", "2025-11"], two, tmp_path / "1")
    (operators,) = (f for f in old if f.table == "dim_operator")
    before = pl.read_parquet(old[operators])
    extra = pl.DataFrame({"operator_key": [99], "operator_name": ["Blauwnet K"]}).cast(
        {"operator_key": before.schema["operator_key"]}
    )
    old[operators] = tmp_path / "before.parquet"
    pl.concat([before.drop("operator_group"), extra]).write_parquet(old[operators])
    needed = {f: p for f, p in old.items() if f.part != "2025-10"}
    made = updated(["2025-11"], two, tmp_path / "2", needed, "data-2")
    assert [f.name for f in made if f.tag == "data-2"] == ["dim_operator.parquet"]
    after = pl.read_parquet(tmp_path / "2" / "dim_operator.parquet")
    assert (
        after.select(before.drop("operator_group").columns)
        .head(before.height)
        .equals(before.drop("operator_group"))
    )
    # Its month isn't loaded now, but its name gets a group all the same.
    assert after.filter(pl.col("operator_key") == 99)["operator_group"].to_list() == ["Blauwnet"]


def test_a_released_file_has_every_column(two: Path, tmp_path: Path) -> None:
    files = updated(["2025-10"], two, tmp_path / "1")
    assert guard.unfit(files) == []
    (stops,) = (f for f in files if f.table == "fct_train_stop")
    older = tmp_path / "older.parquet"
    pl.read_parquet(files[stops]).drop("train_number").write_parquet(older)
    assert guard.unfit({**files, stops: older}) == [
        "fct_train_stop-2025-10.parquet has other columns than the model: train_number"
    ]


@pytest.mark.parametrize(
    ("change", "said"),
    [
        ("SELECT *", []),
        ("SELECT * REPLACE (arrival_delay * 60 AS arrival_delay)", ["180 minutes of delay"]),
        ("SELECT * REPLACE (stop_number < 60 AS arrival_cancelled)", ["% of the arrivals"]),
        ("SELECT * EXCLUDE n FROM (SELECT *, row_number() OVER () AS n", ["50 stops a day"]),
        ("WHERE service_date_key <> 20250331", ["trains on 30 of its 31 days"]),
        ("WHERE service_date_key <> 20250330 OR stop_number < 40", ["a day with 41% of its"]),
    ],
)
def test_a_month_unlike_the_others_is_strange(tmp_path: Path, change: str, said) -> None:
    """Three months with a hundred stops a day, of which three are cancelled."""
    files = {}
    for month, last in (("2025-01", 31), ("2025-02", 28), ("2025-03", 31)):
        number = month.replace("-", "")
        rows = (
            f"SELECT ({number}00 + d)::INTEGER AS service_date_key, i::INTEGER AS stop_number, "
            f"i < 3 AS arrival_cancelled, 3 AS arrival_delay FROM range(1, {last + 1}) AS a(d), "
            "range(100) AS b(i) ORDER BY ALL"
        )
        if month == "2025-03":
            if change.startswith("WHERE"):
                rows = f"SELECT * FROM ({rows}) {change}"
            elif "row_number" in change:
                rows = f"{change} FROM ({rows})) WHERE n % 2 = 0"
            else:
                rows = f"{change} FROM ({rows})"
        name = f"fct_train_stop-{month}.parquet"
        duckdb.execute(f"COPY ({rows}) TO '{tmp_path / name}'")
        files[parquet.File(name, "fct_train_stop", month, "data-1", 1, 1, "")] = tmp_path / name
    found = guard.strange(files, ["2025-03"])
    assert len(found) == len(said), found
    assert all(part in line for part, line in zip(said, found, strict=True))
    assert guard.strange(files, []) == []


def test_every_operator_has_one_name() -> None:
    names = [n for given in transform.OPERATORS.values() for n in given]
    assert len(names) == len(set(names))
    assert set(transform.OPERATORS) == {c.value for c in OperatorCode}
    found = transform.operators(pl.DataFrame({"operator": ["154", "RRReis A", "RRReis K", "Rnet"]}))
    assert dict(found.iter_rows()) == {
        "154": "Blauwnet", "RRReis A": "Arriva", "RRReis K": "RRReis", "Rnet": None,
    }  # fmt: skip
    with pytest.raises(rail.DataError, match="these operators are new: 156, Blauwnet Q; give each"):
        transform.operators(pl.DataFrame({"operator": ["NS", "Blauwnet Q", "156"]}))


def test_a_group_that_a_month_does_not_tell_stays_known(files: Path) -> None:
    """A cause may only be told to passengers this year, and be counted by in another."""
    told = source.read(MONTH, files).causes
    known = transform.causes(told)
    (cause,) = known.filter(pl.col("cause_group") != "unknown")["cause_name_nl"].head(1)
    other = told.with_columns(
        cause=pl.lit(cause), statistical_cause=pl.lit(None, pl.String), cause_group=pl.lit(None)
    ).cast({"cause_group": pl.String})
    group = pl.col("cause_name_nl") == cause
    assert transform.causes(other).filter(group)["cause_group"].to_list() == ["unknown"]
    (kept,) = known.filter(group)["cause_group"]
    assert transform.causes(other, known).filter(group)["cause_group"].to_list() == [kept]


def test_what_runs_in_place_of_a_train_must_be_known() -> None:
    kinds = pl.DataFrame({"train_type": ["Metro ipv trein", "Stopbus ipv trein", "Stoomtrein"]})
    found = dict(transform.train_types(kinds).iter_rows())
    assert found == {"Metro ipv trein": "METRO", "Stopbus ipv trein": "BUS", "Stoomtrein": "TRAIN"}
    with pytest.raises(rail.DataError, match="Boot ipv trein"):
        transform.train_types(pl.DataFrame({"train_type": ["Boot ipv trein"]}))


def test_a_file_says_whose_data_it_is() -> None:
    folder = Path(str(rail.__file__)).parent / "sample"
    for file in release.listed(folder / "files.json"):
        found = duckdb.execute(
            "SELECT decode(key), decode(value) FROM parquet_kv_metadata(?)",
            [str(folder / file.name)],
        ).fetchall()
        assert "Rijden de Treinen" in dict(found)["source"]
        assert "CC BY 4.0" in dict(found)["license"]


def test_the_sample_is_one_whole_day_that_passes_every_check(empty) -> None:
    con = rail.sample()
    stops = con.table("fct_train_stop", database="mart")
    assert stops.service_date_key.nunique().execute() == 1
    assert stops.count().execute() > 60_000
    # In tables, for the check on the comments doesn't look at views.
    folder = release.HERE / "sample"
    parquet.fill(
        empty, metadata, {f: folder / f.name for f in release.listed(folder / "files.json")}
    )
    count, broken = checks.run(empty)
    assert count > 40
    assert not broken


# --- the loader -------------------------------------------------------------


def test_a_fact_gets_the_version_of_its_own_day(frames, empty) -> None:
    """Moved to a day before Amersfoort was renamed, a disruption is at the old Amersfoort."""
    rows = frames["fct_disruption_station"].head(2)
    frames["fct_disruption_station"] = rows.with_columns(
        station=pl.lit("AMF"),
        disruption_number=pl.Series([1, 2], dtype=pl.Int32),
        start_date=pl.Series([date(2019, 12, 31), date(2020, 1, 1)]),
    )
    days = [date(2019, 12, 31), date(2020, 1, 1)]
    more = (
        frames["dim_date"]
        .head(2)
        .with_columns(
            calendar_date=pl.Series(days), date_key=pl.Series([20191231, 20200101], dtype=pl.Int32)
        )
    )
    frames["dim_date"] = pl.concat([frames["dim_date"], more])
    load(empty, metadata, frames)
    assert empty.execute(
        "SELECT disruption_number, station_name FROM mart.fct_disruption_station "
        "JOIN mart.dim_station USING (station_key) ORDER BY 1"
    ).fetchall() == [(1, "Amersfoort"), (2, "Amersfoort Centraal")]


@pytest.mark.parametrize(
    ("table", "changed", "said"),
    [
        (
            "fct_disruption_station",
            {"station": pl.lit("XYZ")},
            "dim_station has no row for station 'XYZ' (1 in all)",
        ),
        ("dim_operator", {"color": pl.lit("red")}, "has extra ['color'] and lacks []"),
        ("dim_operator", {"operator_name": pl.lit("N" * 61)}, "is longer than 60"),
    ],
)
def test_a_frame_that_does_not_fit_says_why(frames, empty, table, changed, said) -> None:
    frames[table] = frames[table].with_columns(**changed)
    with pytest.raises(LoadError) as error:
        load(empty, metadata, frames)
    assert said in str(error.value)


def test_the_same_files_give_the_same_keys(path: Path, tmp_path: Path) -> None:
    again = rail.build(MONTH, tmp_path / "again.duckdb", DATA)
    with duckdb.connect() as con:
        con.execute(f"ATTACH '{path}' AS a (READ_ONLY); ATTACH '{again}' AS b (READ_ONLY)")
        for table in metadata.tables.values():
            one, two = (f'SELECT * FROM {db}.mart."{table.name}"' for db in "ab")
            assert not con.execute(
                f"({one} EXCEPT {two}) UNION ALL ({two} EXCEPT {one})"
            ).fetchall()
