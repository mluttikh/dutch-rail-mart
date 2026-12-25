"""Shape what the source says into the tables of the model.

Each function makes the frame of one table. A fact names its dimensions by their role and
holds their natural key: ``station`` holds ``UT``. The loader looks up the surrogate keys.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING

import polars as pl

if TYPE_CHECKING:
    from collections.abc import Mapping

    from .source import Source

#: Nothing is known before the first station list, so the first version covers it all.
ALWAYS = datetime(1900, 1, 1)

#: Every name that the source has for an operator, by the one name we give it. They belong
#: together because the same train numbers ran under them, not because the names look alike.
#: RRReis A had the name Arriva until 14 December 2025, so it was never a part of RRReis.
OPERATORS = {
    "Arriva": ("Arriva", "69", "RRReis A"),
    "Blauwnet": ("Blauwnet", "154", "155", "Blauwnet A", "Blauwnet K"),
    "Breng": ("Breng",),
    "DB": ("DB", "Deutsche B"),
    "European Sleeper": ("Eu Sleeper", "211"),
    "Eurobahn": ("Eurobahn", "EB"),
    "Keolis": ("Keolis",),
    "NMBS": ("NMBS",),
    "NS": ("NS",),
    "NS International": ("NS Int", "200", "202", "NS Interna"),
    "Qbuzz": ("Qbuzz",),
    "R-net": ("R-net", "137", "R-net NS", "R-net Qb"),
    "RRReis": ("RRReis", "63", "RRReis K"),
    "TCS": ("TCS OV", "970", "TCS"),
    "VIAS": ("VIAS",),
    "ZLSM": ("ZLSM",),
}

#: Two buses in January 2024, on the line of Eurobahn. Nothing says that they were R-net's.
UNCLEAR = ("Rnet",)

#: Other ways in which the trains' files write a station's name.
SPELLINGS = {
    "BERHBT": ("Berlin Hbf", "Berlin Hbf (tief)"),
    "BRUSZ": ("Brussel-Zuid",),
    "EDD": ("Dortmund-Derne",),
    "EDKD": ("Dortmund-Kirchderne",),
    "LAND": ("Landeck-Zams",),
    "WORGL": ("Wörgl Hbf",),
}

#: What a code stands for from a day that no list tells: another station, or a new name. The day
#: is the first on which a train stopped there.
SINCE = {
    "LAND": (datetime(2025, 2, 19), "Venezia Santa Lucia", "I"),
    "LRW": (datetime(2024, 4, 2), "Berlin-Lichtenberg", "D"),
    "OETZ": (datetime(2025, 2, 5), "Verona Porta Nueva", "I"),
}

#: The clock that the times are in, whatever zone the source writes them in.
CLOCK = "Europe/Amsterdam"

#: What makes a new version of a station. A corrected coordinate doesn't.
TRACKED = ("station_name", "station_type", "country_code")


class DataError(Exception):
    """The source says something that the model can't hold."""


def frames(
    source: Source, known: Mapping[str, pl.DataFrame] | None = None
) -> dict[str, pl.DataFrame]:
    """Make the frame of every table, by the table's name.

    ``known`` has the dimensions as they were, for what this part of the source doesn't tell.
    """
    known = known or {}
    return {
        "dim_date": dates(source.stops, source.disruptions),
        "dim_station": stations(source.stations, source.stops, known.get("dim_station")),
        "dim_operator": operators(source.stops, known.get("dim_operator")),
        "dim_train_type": train_types(source.stops),
        "dim_cause": causes(source.causes, known.get("dim_cause")),
        "fct_train_stop": train_stops(source.stops),
        "fct_disruption": disruptions(source.disruptions),
        "fct_disruption_station": disruption_stations(source.disruptions),
    }


def dates(stops: pl.DataFrame, disruptions: pl.DataFrame) -> pl.DataFrame:
    """Every day of every year that something happened in."""
    years = pl.concat(
        [
            stops.select(y=pl.col("service_date").str.slice(0, 4)),
            disruptions.select(y=pl.col("started_at").str.slice(0, 4)),
        ]
    )["y"].cast(pl.Int32)
    first, last = date(int(years.min()), 1, 1), date(int(years.max()), 12, 31)  # ty: ignore[invalid-argument-type]
    day = pl.col("calendar_date")
    return pl.DataFrame({"calendar_date": pl.date_range(first, last, eager=True)}).with_columns(
        date_key=day.dt.strftime("%Y%m%d").cast(pl.Int32),
        calendar_year=day.dt.year(),
        calendar_month=day.dt.strftime("%Y-%m"),
        day_of_week=day.dt.strftime("%A"),
        is_weekend=day.dt.weekday() > 5,  # noqa: PLR2004 — Saturday is 6
    )


def stations(
    lists: Mapping[date, pl.DataFrame], stops: pl.DataFrame, known: pl.DataFrame | None = None
) -> pl.DataFrame:
    """One row for each version of a station, from the lists and then from the stops.

    A station that is in no list keeps its ``known`` name.
    """
    listed = pl.concat(
        frame.with_columns(valid_from=pl.lit(datetime(day.year, day.month, day.day)))
        for day, frame in lists.items()
    ).with_columns(
        # The list of 2017 spells one type in two ways.
        station_type=pl.col("station_type").replace("facultatiefstation", "facultatiefStation"),
        latitude=_degrees("latitude", 90),
        longitude=_degrees("longitude", 180),
    )
    since = pl.DataFrame(
        [(code, *said) for code, said in SINCE.items()],
        schema=["station_code", "valid_from", "station_name", "country_code"],
        orient="row",
    )
    listed = pl.concat([listed, since], how="diagonal")
    now = pl.struct(TRACKED)
    listed = (
        listed.sort("station_code", "valid_from")
        # In 2017 a few coordinates lost their decimal point. The next list has them right.
        .with_columns(
            pl.col("latitude", "longitude").fill_null(strategy="backward").over("station_code")
        )
        .filter((now != now.shift(1).over("station_code")).fill_null(True))
    )
    # Trains also stop where no list knows a station. Their stops give it a name.
    named = stops.select(station_code="station", station_name="station_name")
    if known is not None:
        named = pl.concat([known.select(named.columns), named])
    unlisted = named.unique("station_code", keep="first", maintain_order=True).join(
        listed, on="station_code", how="anti"
    )
    first = pl.int_range(pl.len()).over("station_code") == 0
    found = (
        pl.concat([listed, unlisted], how="diagonal")
        .sort("station_code", "valid_from")
        .with_columns(valid_to=pl.col("valid_from").shift(-1).over("station_code"))
        .with_columns(
            valid_from=pl.when(first).then(ALWAYS).otherwise("valid_from"),
            is_current=pl.col("valid_to").is_null(),
        )
    )
    _same_names(found, stops)
    return found


def _same_names(stations: pl.DataFrame, stops: pl.DataFrame) -> None:
    """Refuse a stop at a station that has another name in the trains' files.

    The source uses a code again for another place, without a word. A list may be later than the
    new name that is in it, so the name of a later version is right too.
    """
    other = (
        stops.select("station", "station_name", day=pl.col("service_date").str.to_date())
        .unique()
        .join(
            stations.select("station_code", "valid_to", listed="station_name"),
            left_on="station",
            right_on="station_code",
        )
        .filter(pl.col("valid_to").is_null() | (pl.col("valid_to") > pl.col("day")))
        .group_by("station", "station_name")
        .agg(
            pl.col("day").min(),
            pl.col("listed").sort_by("valid_to", nulls_last=True).first(),
            right=(pl.col("listed") == pl.col("station_name")).any(),
        )
        .filter(~pl.col("right"))
        .sort("station", "day")
    )
    other = [
        f"  {code} is {listed}, but {name} in the trains' files from {day}"
        for code, name, day, listed, _ in other.iter_rows()
        if name not in SPELLINGS.get(code, ())
    ]
    if other:
        msg = "\n".join(
            [
                "these stations have another name than we know:",
                *other,
                "The same name in another spelling goes in SPELLINGS, and a new name or another "
                "place in SINCE.",
            ]
        )
        raise DataError(msg)


def _degrees(column: str, limit: int) -> pl.Expr:
    value = pl.col(column).cast(pl.Float64)
    return pl.when(value.abs() <= limit).then(value).round(6)


def operators(stops: pl.DataFrame, known: pl.DataFrame | None = None) -> pl.DataFrame:
    """The names of the operators, each with the one name that stays the same.

    That is worked out for the ``known`` names as well, since it may be new or have changed.
    """
    names = stops.select(operator_name="operator")
    if known is not None:
        names = pl.concat([names, known.select("operator_name")])
    names = names.unique()
    group = {name: group for group, given in OPERATORS.items() for name in given}
    new = names.filter(~pl.col("operator_name").is_in([*group, *UNCLEAR]))["operator_name"].sort()
    if new.len():
        msg = f"these operators are new: {', '.join(new)}; give each a place in OPERATORS"
        raise DataError(msg)
    return names.with_columns(
        operator_group=pl.col("operator_name").replace_strict(group, default=None)
    )


def train_types(stops: pl.DataFrame) -> pl.DataFrame:
    """The kinds of train, and what passengers sit in.

    Something that runs "ipv trein", in place of a train, isn't one. If we don't know what it
    is, it must not count as a train either.
    """
    name = pl.col("train_type_name").str.to_lowercase()
    found = (
        stops.select(train_type_name="train_type")
        .unique()
        .with_columns(
            vehicle=pl.when(name.str.contains("taxi"))
            .then(pl.lit("TAXI"))
            .when(name.str.contains("bus"))
            .then(pl.lit("BUS"))
            .when(name.str.contains("metro"))
            .then(pl.lit("METRO"))
            .when(~name.str.contains("ipv trein"))
            .then(pl.lit("TRAIN"))
        )
    )
    unclear = found.filter(pl.col("vehicle").is_null())["train_type_name"].sort()
    if unclear.len():
        msg = f"what runs in place of a train here? {', '.join(unclear)}"
        raise DataError(msg)
    return found


def causes(disruptions: pl.DataFrame, known: pl.DataFrame | None = None) -> pl.DataFrame:
    """Every cause once, whether passengers were told it or it is only counted by.

    The source gives each disruption the group of its *statistical* cause. So the group of a
    cause is read where it is the statistical one, and has to be the same each time. Where it
    never is, the group is the one we knew.
    """
    if known is None:
        known = pl.DataFrame(schema={"cause_name_nl": pl.String, "cause_group": pl.String})
    before = known.select("cause_name_nl", before="cause_group")
    groups = (
        disruptions.group_by(cause_name_nl="statistical_cause")
        .agg(pl.col("cause_group").drop_nulls().unique().sort())
        .with_columns(n=pl.col("cause_group").list.len())
    )
    torn = groups.filter(pl.col("n") > 1)
    if torn.height:
        msg = f"these causes are in more than one group: {torn.rows()}"
        raise DataError(msg)
    english = pl.concat(
        [
            disruptions.select(cause_name_nl="cause", cause_name="cause_en"),
            disruptions.select(
                cause_name_nl="statistical_cause", cause_name="statistical_cause_en"
            ),
        ]
    ).unique("cause_name_nl", keep="last", maintain_order=True)
    return (
        english.join(groups, on="cause_name_nl", how="left")
        .join(before, on="cause_name_nl", how="left")
        .select(
            "cause_name_nl",
            "cause_name",
            cause_group=pl.coalesce(
                pl.col("cause_group").list.first(), "before", pl.lit("unknown")
            ),
        )
    )


def train_stops(stops: pl.DataFrame) -> pl.DataFrame:
    """The stops, with no delay where nothing arrived or left."""
    return (
        stops.with_columns(
            pl.col("service_date").str.to_date(),
            pl.col("stop_number", "service_number").cast(pl.Int32),
            # People compare these with the clock at the station, so the zone is left out.
            pl.col("planned_arrival", "planned_departure")
            .str.to_datetime("%Y-%m-%dT%H:%M:%S%:z", time_unit="us")
            .dt.convert_time_zone(CLOCK)
            .dt.replace_time_zone(None),
            *(_flag(f"{w}_cancelled") for w in ("arrival", "departure")),
        )
        .with_columns(
            # The source writes 0 for a cancelled stop, which would count as on time.
            pl.when(~pl.col(f"{w}_cancelled"))
            .then(pl.col(f"{w}_delay").cast(pl.Int32))
            .alias(f"{w}_delay")
            for w in ("arrival", "departure")
        )
        .drop("station_name")
    )


def _flag(column: str) -> pl.Expr:
    return pl.col(column).replace_strict({"true": True, "false": False}, return_dtype=pl.Boolean)


def _started(disruptions: pl.DataFrame) -> pl.DataFrame:
    return disruptions.with_columns(
        pl.col("disruption_number", "duration").cast(pl.Int32),
        pl.col("started_at", "ended_at").str.to_datetime(),
    ).with_columns(start_date=pl.col("started_at").dt.date())


def disruptions(disruptions: pl.DataFrame) -> pl.DataFrame:
    """The disruptions, each with both of its causes."""
    return _started(disruptions).drop(
        "station_codes", "cause_en", "statistical_cause_en", "cause_group"
    )


def disruption_stations(disruptions: pl.DataFrame) -> pl.DataFrame:
    """One row for each station that a disruption names."""
    return (
        _started(disruptions)
        .select("disruption_number", "start_date", station=pl.col("station_codes").str.split(","))
        .explode("station")
        .with_columns(pl.col("station").str.strip_chars())
        .filter(pl.col("station") != "")
        .unique(maintain_order=True)
    )
