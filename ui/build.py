"""Assemble ui/index.html from template.html + data computed by the pipeline.

  uv run python -m src movement_series --history-dir history --output output/movement_series.parquet
  uv run python -m src movement_parents --history-dir history --output output/movement_parents.parquet
  uv run python ui/build.py

The server (`python -m server`) runs this per upload with --data-dir/--history-dir/
--output-dir/--html pointing at the run folder. Defaults reproduce the sample build.
"""
import argparse
import datetime as dt
import json
import pathlib
import sys

import polars as pl

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from src import evolution, movement
from src.company_fg import COMPANY_FG_VERSION
from src.movement import normalise, read_raw_reports
from ui.company_fg_data import build_payload as company_fg_payload
from ui.company_fg_data import build_payload_for_upgrade as company_fg_upgrade_payload
from ui.filter_data import enrich_payload
from ui.movement_data import payload as movement_payload
from ui.not_actionables_data import build_payload as not_actionables_payload
from ui.render import render
from ui.rescue_data import build_pages as action_plan_pages
from ui.run_rate_data import build_current
from ui.sales_push_data import build_payload as sales_push_payload
from ui.status_data import build_payload, finalize_snapshot
from ui.transfer_data import build_payload as transfer_payload

d = pathlib.Path(__file__).parent
_ap = argparse.ArgumentParser(description=__doc__)
_ap.add_argument('--data-dir', type=pathlib.Path, default=d.parent / 'sample_input')
_ap.add_argument('--history-dir', type=pathlib.Path, default=d.parent / 'history')
_ap.add_argument('--output-dir', type=pathlib.Path, default=d.parent / 'output')
_ap.add_argument('--html', type=pathlib.Path, default=d / 'index.html')
_ap.add_argument('--frozen', action='store_true', help='reuse this run’s frozen report, rates and DOH data')
_ap.add_argument('--finalize-snapshot', action='store_true', help='new unpublished runs only: finalize current snapshot from final inference')
_ap.add_argument('--payload', type=pathlib.Path, default=None, help='write run data instead of a full HTML page')
_ap.add_argument('--skip-evolution', action='store_true', help='defer evolution cache build to on-demand requests')
_ap.add_argument('--skip-wire-cache', action='store_true', help='skip writing sibling wire/ slices next to --payload')
_args = _ap.parse_args()
if _args.frozen and _args.finalize_snapshot:
    _ap.error('--frozen and --finalize-snapshot are mutually exclusive')
DATA, HIST, OUT, HTML = (p.resolve() for p in (_args.data_dir, _args.history_dir, _args.output_dir, _args.html))
raw_history = read_raw_reports(HIST)
history = pl.concat([normalise(f) for f in raw_history], how='vertical_relaxed')
series = movement_payload(history)
months = [dt.date.fromisoformat(m) for m in series['dates']]
# Match the actual saved opening date, including gaps in the monthly calendar.
opening = dt.date.fromisoformat(series['opening_date']).replace(day=1)
status_months = list(dict.fromkeys([opening, *[m.replace(day=1) for m in months]]))
if _args.frozen:
    if _args.payload is None:
        raise ValueError('--frozen requires an existing --payload')
    try:
        existing = json.loads(_args.payload.read_text())
        series['doh'] = existing['SERIES']['doh']
        status = existing['STATUS']
    except (OSError, ValueError, KeyError) as exc:
        raise SystemExit('Frozen dashboard data could not be read; accepted results are unchanged') from exc
    # Legacy derived totals may differ from history. Reconcile the read payload
    # to immutable accepted snapshots without recalculating any frozen amounts.
    status = build_payload(HIST, status_months)
    payload = {**existing, 'SERIES': series, 'STATUS': status}
    # The action plan pages depend only on this run's frozen report, last month's saved plans and
    # its shelf-life file, so rebuilding them here is idempotent and upgrades older runs.
    payload.pop('RESCUE', None)
    payload['ACTIONPLANS'] = action_plan_pages(pl.read_parquet(OUT / 'inferred_report.parquet'), raw_history, DATA, OUT)
else:
    latest_saved = None
    for path in sorted(HIST.glob('*.xlsx'), reverse=True):
        candidate = pl.read_excel(path, sheet_id=1, infer_schema_length=0)
        dates = candidate['report_date'].cast(pl.String).str.slice(0, 10).str.to_date()
        if months[-1] in dates:
            latest_saved = candidate
            break
    if latest_saved is None:
        raise ValueError('Latest movement snapshot is absent from saved reports')
    current, refreshed, doh, impact = build_current(DATA, latest_saved, months[-1], OUT)
    if _args.finalize_snapshot:
        finalize_snapshot(current, HIST)
        raw_history = read_raw_reports(HIST)
        history = pl.concat([normalise(f) for f in raw_history], how='vertical_relaxed')
        series = movement_payload(history)
        movement.build_series(history_dir=HIST).write_parquet(OUT / 'movement_series.parquet')
        movement.build_parent_series(history_dir=HIST).write_parquet(OUT / 'movement_parents.parquet')
    (OUT / 'run_rate_impact.json').write_text(json.dumps(impact, indent=2) + '\n')
    (OUT / 'current_measures.json').write_text(json.dumps(impact['measures_after'], indent=2) + '\n')
    series['doh'] = doh
    batch = current.sort('total_closing_stock_bdt', descending=True, nulls_last=True).head(400).to_dicts()
    status = build_payload(HIST, status_months)
    transfer = transfer_payload(current, DATA, OUT)
    sales_push = sales_push_payload(DATA, current)
    action_plans = action_plan_pages(current, raw_history, DATA, OUT)
    payload = {'SALESPUSH': sales_push, 'TRANSFER': transfer, 'BATCH': batch, 'SERIES': series,
               'MEASURES': impact['measures_after'], 'STATUS': status, 'ACTIONPLANS': action_plans}
# Planning statuses belong to the saved snapshot, including accepted uploads in --frozen mode.
# Read every batch and preserve each month's stored measures and prices.
payload['NOTACTIONABLES'] = not_actionables_payload(raw_history)
payload = enrich_payload(payload, raw_history, pl.read_parquet(OUT / 'inferred_report.parquet'), DATA)
if not (_args.frozen and isinstance(payload.get('COMPANYFG'), dict) and payload['COMPANYFG'].get('version') == COMPANY_FG_VERSION):
    company_fg = (
        company_fg_upgrade_payload(DATA, payload.get('COMPANYFG'))
        if _args.frozen
        else company_fg_payload(DATA)
    )
    if company_fg:
        payload['COMPANYFG'] = company_fg
    else:
        payload.setdefault('COMPANYFG', {})
# Inventory evolution graphs for every lens and unit; the server builds any missing one on first request.
if not _args.skip_evolution:
    try:
        evo = evolution.build_all(HIST, DATA, OUT / 'evolution')
        print(f'evolution: {"reused" if evo["cached"] else "built in " + str(evo["build_s"]) + "s"}')
    except (OSError, ValueError, pl.exceptions.PolarsError) as exc:
        print(f'evolution: skipped ({exc.__class__.__name__}: {exc})')
if _args.payload:
    import uuid

    from ui.wire_cache import replace_file_with_retry

    tmp_payload = _args.payload.with_name(f'.{_args.payload.name}.{uuid.uuid4().hex[:8]}.tmp')
    try:
        tmp_payload.write_text(json.dumps(payload, separators=(',', ':'), allow_nan=False, default=str))
        replace_file_with_retry(tmp_payload, _args.payload)
    except BaseException:
        tmp_payload.unlink(missing_ok=True)
        raise
    if not _args.skip_wire_cache:
        from ui.wire_cache import write_wire_cache

        write_wire_cache(payload, _args.payload, _args.payload.parent / 'wire')
else:
    HTML.write_text(render(payload))
print(f'built: {len(series["brands"])} brands x {len(months)} months ({series["labels"][0]}-{series["labels"][-1]})')
