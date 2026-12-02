"""Persistent viewing scope; never changes saved calculations or settlement inputs."""
from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING

from .errors import RunError

if TYPE_CHECKING:
    import polars as pl

KEYS = ('town', 'brand', 'material')
COLUMNS = {'town': 'Town', 'brand': 'Brand Name', 'material': 'Material Code'}


def normalise(raw: object) -> dict:
    if not isinstance(raw, dict) or set(raw) - set(KEYS):
        raise RunError('Global filters must contain only town, brand and material rules')
    result = {}
    for key, rule in raw.items():
        if (not isinstance(rule, dict) or set(rule) != {'mode', 'values'}
                or rule['mode'] not in ('include', 'exclude')
                or not isinstance(rule['values'], list)
                or len(rule['values']) > 10000
                or any(not isinstance(v, str) or len(v) > 500 for v in rule['values'])):
            raise RunError(f'Invalid {key} global filter')
        values = sorted({v.strip() for v in rule['values']})
        # Empty exclusion has no effect. Empty inclusion deliberately matches nothing.
        if values or rule['mode'] == 'include':
            result[key] = {'mode': rule['mode'], 'values': values}
    return result


def matches(row: dict, rules: dict) -> bool:
    return all((str(row.get(key) or '').strip() in rule['values']) == (rule['mode'] == 'include')
               for key, rule in rules.items())


def frame_scope(frame: pl.DataFrame, rules: dict) -> pl.DataFrame:
    import polars as pl

    for key, rule in rules.items():
        selected = pl.col(COLUMNS[key]).cast(pl.String).fill_null('').str.strip_chars().is_in(rule['values'])
        frame = frame.filter(selected if rule['mode'] == 'include' else ~selected)
    return frame


def catalog(frames: Iterable[pl.DataFrame]) -> dict:
    values = {key: {} for key in KEYS}
    for frame in frames:
        for key, column in COLUMNS.items():
            if column not in frame.columns:
                continue
            cols = [column] + (['material_desc'] if key == 'material' and 'material_desc' in frame.columns else [])
            for row in frame.select(cols).unique().iter_rows(named=True):
                value = str(row[column] or '').strip()
                desc = str(row.get('material_desc') or '').strip()
                values[key][value] = {'value': value, 'label': f'{desc} · {value}' if desc else value or '(Blanks)'}
    return {key: sorted(options.values(), key=lambda o: o['label'].casefold()) for key, options in values.items()}


def intersect(filters: dict, rules: dict, available: dict) -> dict:
    """Resolve exclusions and intersect local requests. An empty list stays empty."""
    result = dict(filters)
    for key, rule in rules.items():
        universe = set(available[key])
        chosen = set(rule['values']) & universe if rule['mode'] == 'include' else universe - set(rule['values'])
        if key in filters:
            chosen &= set(filters[key])
        result[key] = sorted(chosen)
    return result
