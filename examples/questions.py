"""The four questions this mart was made for, asked with Ibis.

    python examples/questions.py            # the last month; downloads 13 MB once
    python examples/questions.py 2024 2025  # two years
    python examples/questions.py --sample   # one day, from the package itself

"Late" is five minutes or more here. The operators and the government each have a definition of
their own, so these figures aren't the official ones.
"""

from __future__ import annotations

import sys

import ibis
from ibis import _

import dutch_rail_mart as rail

LATE = 5

#: So many of the busiest stations count as large.
LARGE = 50


def tables(con):
    """Give a function that opens a table of the mart."""
    return lambda name: con.table(name, database="mart")


def arrivals(con):
    """Arrivals of trains that did arrive, with the station and the day. No buses."""
    t = tables(con)
    return (
        t("fct_train_stop")
        .filter(_.arrival_delay.notnull())
        .join(t("dim_train_type"), "train_type_key")
        .filter(_.vehicle == "TRAIN")
        .join(t("dim_station"), "station_key")
        .join(t("dim_date"), _.service_date_key == t("dim_date").date_key)
    )


def where_are_trains_late(con):
    """Large stations in the Netherlands, by the share of arrivals that were late."""
    return (
        arrivals(con)
        .filter(_.country_code == "NL")
        .group_by(_.station_name)
        .agg(arrivals=_.count(), late=(_.arrival_delay >= LATE).mean())
        .order_by(ibis.desc("arrivals"), "station_name")
        .limit(LARGE)
        .order_by(ibis.desc("late"), "station_name")
        .limit(10)
    )


def on_which_days(con):
    """The days with the largest share of late arrivals."""
    return (
        arrivals(con)
        .group_by(_.calendar_date, _.day_of_week)
        .agg(arrivals=_.count(), late=(_.arrival_delay >= LATE).mean())
        .order_by(ibis.desc("late"))
        .limit(5)
    )


def what_lasts_longer(con):
    """How long a disruption lasts, for a signal failure and for a broken train."""
    t = tables(con)
    cause = t("dim_cause")
    return (
        t("fct_disruption")
        .join(cause, _.statistical_cause_key == cause.cause_key)
        .filter(_.cause_name.isin(["signal failure", "broken down train"]))
        .group_by(_.cause_name)
        .agg(
            disruptions=_.count(),
            median_minutes=_.duration.median(),
            mean_minutes=_.duration.mean(),
        )
        .order_by("cause_name")
    )


def which_stations_suffer_most(con):
    """The stations that the most disruptions touched."""
    t = tables(con)
    return (
        t("fct_disruption_station")
        .join(t("dim_station"), "station_key")
        .group_by(_.station_name)
        .agg(disruptions=_.count())
        .order_by(ibis.desc("disruptions"), "station_name")
        .limit(5)
    )


QUESTIONS = (
    where_are_trains_late,
    on_which_days,
    what_lasts_longer,
    which_stations_suffer_most,
)


def main() -> None:
    """Print each question with its answer."""
    months = sys.argv[1:]
    con = rail.sample() if "--sample" in months else rail.connect(months or None)
    for question in QUESTIONS:
        print(question.__name__.replace("_", " ").capitalize() + "?")
        print(question(con).to_polars())


if __name__ == "__main__":
    main()
