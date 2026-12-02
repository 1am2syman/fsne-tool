"""Compact joint facts for client-side filter counts, without exposing report measures."""
from __future__ import annotations

from collections.abc import Iterable

import polars as pl


def count_facts(frames: Iterable[pl.DataFrame], columns: dict[str, str], *, noun: str) -> dict:
    """Group dimension tuples with multiplicity; every supplied source row counts once."""
    keys = list(columns)
    facts = []
    for frame in frames:
        if not set(columns.values()) <= set(frame.columns):
            continue
        facts.append(frame.select(
            pl.col(column).cast(pl.String).fill_null('').str.strip_chars().alias(key)
            for key, column in columns.items()
        ).group_by(keys).len(name='count'))
    grouped = (pl.concat(facts).group_by(keys).agg(pl.col('count').sum()).sort(keys)
               if facts else None)
    return {'keys': keys, 'noun': noun,
            'rows': [list(row) for row in grouped.select(*keys, 'count').iter_rows()] if grouped is not None else []}
