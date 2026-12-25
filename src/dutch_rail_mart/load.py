"""Fill any mart that varda describes, knowing nothing but its ``tables.py``.

There is no railway in this file, on purpose. It reads what varda writes in each column's
``info``: the role of a column, the table it points to, and how a dimension keeps history.
If it holds up here, it can move to varda.
"""

from __future__ import annotations

from graphlib import TopologicalSorter
from typing import TYPE_CHECKING

import polars as pl
import sqlalchemy as sa

if TYPE_CHECKING:
    from collections.abc import Mapping

    import duckdb

_TYPES: tuple[tuple[type, pl.DataType], ...] = (
    (sa.Boolean, pl.Boolean()),
    (sa.Integer, pl.Int32()),
    (sa.DateTime, pl.Datetime("us")),
    (sa.Date, pl.Date()),
    (sa.String, pl.String()),
)


class LoadError(Exception):
    """A frame doesn't fit its table."""


def load(
    con: duckdb.DuckDBPyConnection,
    metadata: sa.MetaData,
    frames: Mapping[str, pl.DataFrame],
    known: Mapping[str, pl.DataFrame] | None = None,
) -> dict[str, int]:
    """Insert each frame into its table, and say how many rows each table got.

    A frame holds the table's columns by name. In place of a foreign key ``station_key`` it
    holds ``station``, with the natural key. A surrogate key may be left out: the rows are then
    numbered in the order of their natural key, so the same data gets the same keys.

    ``known`` has the dimensions as they were. What is in them keeps its key, and stays if the
    frame lacks it, so that the facts of an earlier load still point to the right rows.
    """
    known = known or {}
    tables = {t.name: t for t in metadata.tables.values()}
    if set(frames) != set(tables):
        msg = f"these tables and frames don't match: {sorted(set(frames) ^ set(tables))}"
        raise LoadError(msg)
    needs = {
        n: {c.info["referenced_table"] for c in _references(t)} - {n} for n, t in tables.items()
    }
    loaded: dict[str, pl.DataFrame] = {}
    counts = {}
    for name in TopologicalSorter(needs).static_order():
        table = tables[name]
        frame = _numbered(table, frames[name], known.get(name))
        for column in _references(table):
            frame = _keyed(frame, table, column, tables, loaded)
        frame = _fitted(table, frame)
        if table.info["role"] == "DIMENSION":
            frame = loaded[name] = _kept(table, frame, known.get(name))
        con.register("frame", frame)
        con.execute(f'INSERT INTO "{table.schema}"."{name}" BY NAME SELECT * FROM frame')
        con.unregister("frame")
        counts[name] = frame.height
    return counts


def _with_role(table: sa.Table, role: str) -> list[str]:
    return [c.name for c in table.columns if c.info["role"] == role]


def _references(table: sa.Table) -> list[sa.Column]:
    return [c for c in table.columns if "referenced_table" in c.info]


def _numbered(table: sa.Table, frame: pl.DataFrame, known: pl.DataFrame | None) -> pl.DataFrame:
    """Give the rows a surrogate key, if the table has one that the frame leaves out.

    A row that is known keeps its key, and a new one gets the next that is free.
    """
    for key in _with_role(table, "SURROGATE_KEY"):
        if key in frame.columns:
            continue
        order = _with_role(table, "NATURAL_KEY") + _with_role(table, "VERSION_START")
        frame = frame.sort(order)
        if known is None:
            frame = frame.with_row_index(key, offset=1)
            continue
        frame = frame.join(known.select(*order, key), on=order, how="left", maintain_order="left")
        last, new = known[key].max() or 0, pl.col(key).is_null()
        frame = frame.with_columns(
            pl.when(new).then(new.cast(pl.Int64).cum_sum() + last).otherwise(key).alias(key)
        )
    return frame


def _kept(table: sa.Table, frame: pl.DataFrame, known: pl.DataFrame | None) -> pl.DataFrame:
    """Add the known rows that the frame lacks, and put all in the order of their key."""
    key = [c.name for c in table.primary_key]
    # Only with rows to add, for the known ones may be of before the table got a column.
    if known is not None and (lacking := known.join(frame, on=key, how="anti")).height:
        frame = pl.concat([frame, _fitted(table, lacking)])
    return frame.sort(key)


def _keyed(
    frame: pl.DataFrame,
    table: sa.Table,
    column: sa.Column,
    tables: Mapping[str, sa.Table],
    loaded: Mapping[str, pl.DataFrame],
) -> pl.DataFrame:
    """Replace a role's natural key by the key of the row that it names.

    In a dimension with history that is the version in force on the row's date.
    """
    if column.name in frame.columns:
        return frame
    role = column.name.removesuffix("_key")
    if role not in frame.columns:
        msg = f"{table.name}: the frame has neither {role} nor {column.name}"
        raise LoadError(msg)
    target = tables[column.info["referenced_table"]]
    (natural,) = _with_role(target, "NATURAL_KEY")
    key = column.info["referenced_column"]
    start = next(iter(_with_role(target, "VERSION_START")), None)
    rows = loaded[target.name].select(
        pl.col(natural).alias(role), pl.col(key).alias(column.name), *([start] if start else [])
    )
    if start:
        when = _date_role(table, tables)
        out = (
            frame.with_row_index("_row")
            .sort(when)
            .join_asof(
                rows.sort(start).with_columns(pl.col(start).cast(frame.schema[when])),
                left_on=when,
                right_on=start,
                by=role,
                check_sortedness=False,
            )
            .sort("_row")
            .drop("_row", start)
        )
    else:
        out = frame.join(rows, on=role, how="left", maintain_order="left")
    lost = out.filter(pl.col(role).is_not_null() & pl.col(column.name).is_null())[role].unique()
    if lost.len():
        some = ", ".join(map(repr, lost.sort().head(5)))
        msg = f"{table.name}: {target.name} has no row for {role} {some} ({lost.len()} in all)"
        raise LoadError(msg)
    return out


def _date_role(table: sa.Table, tables: Mapping[str, sa.Table]) -> str:
    """Name the one role by which a table points to a calendar."""
    found = []
    for column in _references(table):
        target = tables[column.info["referenced_table"]]
        natural = [target.columns[n] for n in _with_role(target, "NATURAL_KEY")]
        if len(natural) == 1 and type(natural[0].type) is sa.Date:
            found.append(column.name.removesuffix("_key"))
    if len(found) != 1:
        msg = f"{table.name} has {len(found)} dates, so which version counts isn't clear: {found}"
        raise LoadError(msg)
    return found[0]


def _fitted(table: sa.Table, frame: pl.DataFrame) -> pl.DataFrame:
    """Keep the table's columns, each in the type of the model, and refuse what doesn't fit.

    A column that nobody expects is a mistake in the transformation. So is a missing one,
    unless the model allows it to be empty: then this says which, for it is as likely a typo.
    DuckDB accepts a text of any length, so the length is looked at here. Not that of a code: the
    checks say that it isn't in its list, which tells more than that it is too long.
    """
    roles = {c.name.removesuffix("_key") for c in _references(table)}
    extra = set(frame.columns) - set(table.columns.keys()) - roles
    missing = set(table.columns.keys()) - set(frame.columns)
    if extra or missing:
        msg = f"{table.name}: the frame has extra {sorted(extra)} and lacks {sorted(missing)}"
        raise LoadError(msg)
    for column in table.columns:
        length = getattr(column.type, "length", None)
        if length and "codes" not in column.info:
            long = frame.filter(pl.col(column.name).str.len_chars() > length)[column.name]
            if long.len():
                msg = f"{table.name}.{column.name}: {long[0]!r} is longer than {length}"
                raise LoadError(msg)
    try:
        return frame.select(pl.col(c.name).cast(_type(c)) for c in table.columns)
    except pl.exceptions.PolarsError as exc:
        msg = f"{table.name}: {exc}"
        raise LoadError(msg) from exc


def _type(column: sa.Column) -> pl.DataType:
    kind = column.type
    if isinstance(kind, sa.Numeric) and not isinstance(kind, sa.Float):
        return pl.Decimal(kind.precision, kind.scale or 0)
    for sql, polars in _TYPES:
        if isinstance(kind, sql):
            return polars
    msg = f"{column.table.name}.{column.name}: no type for {kind!r} yet"
    raise LoadError(msg)
