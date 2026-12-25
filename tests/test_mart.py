"""The whole way, from a sample of the source's own files to an answer."""

from __future__ import annotations

import shutil
import urllib.error
import urllib.request
from datetime import date, datetime
from email.message import Message
from pathlib import Path

import duckdb
import polars as pl
import pytest

import dutch_rail_mart as rail
from dutch_rail_mart import checks, parquet, release, source, transform
from dutch_rail_mart.__main__ import main
from dutch_rail_mart.build import empty as make_tables
from dutch_rail_mart.load import LoadError, load
from dutch_rail_mart.schema.tables import metadata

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
    con = rail.connect(path)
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
    with pytest.raises(rail.BuildError, match="holds a code of CauseCode") as error:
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
    assert "dim_station: station_type holds a code of StationTypeCode: ('gigastation'" in said
    assert target.read_bytes() == before
    assert {p.name for p in tmp_path.iterdir()} == {"files", "rail.duckdb"}


def test_a_file_named_after_the_schema_is_refused(tmp_path: Path) -> None:
    with pytest.raises(rail.BuildError, match="call the file something else"):
        rail.build(MONTH, tmp_path / "mart.duckdb", DATA)


# --- the released tables ----------------------------------------------------


@pytest.fixture
def released(path: Path, tmp_path: Path, monkeypatch) -> release.Release:
    """Release the small mart from a folder, to a computer that has nothing yet."""
    there = tmp_path / "there"
    with duckdb.connect(str(path), read_only=True) as con:
        files = parquet.write(con, metadata, there / "data-1", {"it's": "a test"})
    made = release.Release("data-1", tuple(files))
    monkeypatch.setattr(release, "BASE", there.as_uri())
    monkeypatch.setattr(release, "listed", lambda *_: made)
    monkeypatch.setattr(release, "folder", lambda: tmp_path / "here")
    return made


def test_the_released_tables_are_the_built_ones(path: Path, released, tmp_path: Path) -> None:
    con = rail.connect()
    for table in metadata.tables.values():
        assert con.table(table.name, database="mart").count().execute() > 0
    con.disconnect()
    made = tmp_path / "here" / "data-1.duckdb"
    with duckdb.connect() as con:
        con.execute(f"ATTACH '{path}' AS a (READ_ONLY); ATTACH '{made}' AS b (READ_ONLY)")
        for table in metadata.tables.values():
            one, two = (f'SELECT * FROM {db}.mart."{table.name}"' for db in "ab")
            assert not con.execute(
                f"({one} EXCEPT ALL {two}) UNION ALL ({two} EXCEPT ALL {one})"
            ).fetchall()
        ((comments,),) = con.execute(
            "SELECT count(*) FROM duckdb_tables() WHERE database_name = 'b' AND comment <> ''"
        ).fetchall()
        assert comments == len(metadata.tables)


def test_it_downloads_once(released, monkeypatch, capsys) -> None:
    assert main(["get"]) == 0
    said = capsys.readouterr()
    assert "downloading data-1" in said.err
    monkeypatch.setattr("urllib.request.urlopen", None)
    assert main(["get"]) == 0
    again = capsys.readouterr()
    assert again.out == said.out
    assert not again.err


def test_files_that_are_here_need_no_connection(released, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("urllib.request.urlopen", None)
    assert release.database(tmp_path / "there" / "data-1").exists()


def test_without_a_connection_it_says_what_works(released, monkeypatch, capsys) -> None:
    def refuse(url: str, timeout: int):
        raise urllib.error.URLError("no route to host")

    monkeypatch.setattr("urllib.request.urlopen", refuse)
    assert main(["get"]) == 1
    said = capsys.readouterr().err
    assert "no route to host" in said
    assert "sample() works" in said
    assert released.url(released.files[-1]) in said


@pytest.mark.parametrize("how", ["cut short", "changed"])
def test_a_file_that_is_not_the_released_one_is_refused(released, tmp_path: Path, how) -> None:
    last = released.files[-1]
    file = tmp_path / "there" / "data-1" / last.name
    data = file.read_bytes()
    file.write_bytes(data[:-1] if how == "cut short" else data[:-1] + b"?")
    with pytest.raises(rail.DownloadError, match="didn't arrive as it was released"):
        rail.connect()
    here = tmp_path / "here"
    # What did arrive stays, for the next try.
    assert {p.name for p in here.rglob("*") if p.is_file()} == {f.name for f in released.files[:-1]}
    with pytest.raises(rail.FileError, match="isn't the file it should be"):
        release.database(tmp_path / "there" / "data-1")
    assert not list(here.glob("*.duckdb"))
    file.write_bytes(data)
    rail.connect().disconnect()


def test_a_file_says_whose_data_it_is() -> None:
    folder = Path(str(rail.__file__)).parent / "sample"
    for file in release.listed("sample/files.json").files:
        found = duckdb.execute(
            "SELECT decode(key), decode(value) FROM parquet_kv_metadata(?)",
            [str(folder / file.name)],
        ).fetchall()
        assert "Rijden de Treinen" in dict(found)["source"]
        assert "CC BY 4.0" in dict(found)["license"]


def test_the_sample_is_one_whole_day_that_passes_every_check() -> None:
    con = rail.sample()
    stops = con.table("fct_train_stop", database="mart")
    assert stops.service_date_key.nunique().execute() == 1
    assert stops.count().execute() > 60_000
    count, broken = checks.run(con.con)
    assert count > 40
    assert not broken


def test_the_sample_is_a_part_of_the_release() -> None:
    whole, part = release.listed(), release.listed("sample/files.json")
    assert whole.tag == part.tag
    of = {f.table: f for f in part.files}
    assert set(of) == {f.table for f in whole.files} == {t.name for t in metadata.tables.values()}
    for file in whole.files:
        if file.table.startswith("dim_"):
            assert of[file.table] == file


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
