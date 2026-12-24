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

#: What makes a new version of a station. A corrected coordinate doesn't.
TRACKED = ("station_name", "station_type", "country_code")


class DataError(Exception):
    """The source says something that the model can't hold."""


def frames(source: Source) -> dict[str, pl.DataFrame]:
    """Make the frame of every table, by the table's name."""
    return {
        "dim_date": dates(source.stops, source.disruptions),
        "dim_station": stations(source.stations, source.stops),
        "dim_operator": source.stops.select(operator_name="operator").unique(),
        "dim_train_type": train_types(source.stops),
        "dim_cause": causes(source.disruptions),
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


def stations(lists: Mapping[date, pl.DataFrame], stops: pl.DataFrame) -> pl.DataFrame:
    """One row for each version of a station, from the lists and then from the stops."""
    listed = pl.concat(
        frame.with_columns(valid_from=pl.lit(datetime(day.year, day.month, day.day)))
        for day, frame in lists.items()
    ).with_columns(
        # The list of 2017 spells one type in two ways.
        station_type=pl.col("station_type").replace("facultatiefstation", "facultatiefStation"),
        latitude=_degrees("latitude", 90),
        longitude=_degrees("longitude", 180),
    )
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
    unlisted = (
        stops.select(station_code="station", station_name="station_name")
        .unique("station_code", keep="first", maintain_order=True)
        .join(listed, on="station_code", how="anti")
    )
    first = pl.int_range(pl.len()).over("station_code") == 0
    return (
        pl.concat([listed, unlisted], how="diagonal")
        .sort("station_code", "valid_from")
        .with_columns(valid_to=pl.col("valid_from").shift(-1).over("station_code"))
        .with_columns(
            valid_from=pl.when(first).then(ALWAYS).otherwise("valid_from"),
            is_current=pl.col("valid_to").is_null(),
        )
    )


def _degrees(column: str, limit: int) -> pl.Expr:
    value = pl.col(column).cast(pl.Float64)
    return pl.when(value.abs() <= limit).then(value).round(6)


def train_types(stops: pl.DataFrame) -> pl.DataFrame:
    """The kinds of train, and what passengers sit in."""
    name = pl.col("train_type_name").str.to_lowercase()
    return (
        stops.select(train_type_name="train_type")
        .unique()
        .with_columns(
            vehicle=pl.when(name.str.contains("taxi"))
            .then(pl.lit("TAXI"))
            .when(name.str.contains("bus"))
            .then(pl.lit("BUS"))
            .otherwise(pl.lit("TRAIN"))
        )
    )


def causes(disruptions: pl.DataFrame) -> pl.DataFrame:
    """Every cause once, whether passengers were told it or it is only counted by.

    The source gives each disruption the group of its *statistical* cause. So the group of a
    cause is read where it is the statistical one, and has to be the same each time.
    """
    known = (
        disruptions.group_by(cause_name_nl="statistical_cause")
        .agg(pl.col("cause_group").drop_nulls().unique().sort())
        .with_columns(n=pl.col("cause_group").list.len())
    )
    torn = known.filter(pl.col("n") > 1)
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
    return english.join(known, on="cause_name_nl", how="left").select(
        "cause_name_nl",
        "cause_name",
        cause_group=pl.col("cause_group").list.first().fill_null("unknown"),
    )


def train_stops(stops: pl.DataFrame) -> pl.DataFrame:
    """The stops, with no delay where nothing arrived or left."""
    return (
        stops.with_columns(
            pl.col("service_date").str.to_date(),
            pl.col("stop_number", "service_number").cast(pl.Int32),
            # The offset is dropped: people compare these with the clock at the station.
            pl.col("planned_arrival", "planned_departure").str.slice(0, 19).str.to_datetime(),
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
