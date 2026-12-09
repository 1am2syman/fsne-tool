"""Mathematical, real-history and lifecycle verification for Rule A + in-app resolution."""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import polars as pl
import pytest

from server.errors import RunError
from server.plan_baseline import build_baseline
from server.runs import Store
from src import classification, rescue
from tests.test_plan_import import check, fake_rebuild, returned, seed

ROOT = Path(__file__).resolve().parent.parent


def test_exhaustive_rule_a_boundary_matrix_guarantees_zero_conflicts():
    rows = []
    for rsl in (-10, 0, 89, 90, 91, 300, 301, 400, None):
        for exp_bdt, exp_kl, lnd_bdt, lnd_kl in [
            (0.0, 0.0, 0.0, 0.0),
            (1e-12, 0.0, 0.0, 0.0),
            (0.0, 0.0, 0.0, 1e-12),
            (50.0, 0.5, 10.0, 0.1),
            (None, 0.5, None, 0.0),
            (None, 0.0, None, 0.0),
            (0.0, None, 0.0, None),
            (-1.0, 0.0, 0.0, 0.0),
            (float("inf"), 1.0, 0.0, 0.0),
        ]:
            for demand in (None, 0.0, 1.5, -1.0, float("nan")):
                rows.append({
                    "rsl_days": rsl,
                    "exposure_bdt": exp_bdt, "exposure_kl": exp_kl,
                    "lnd_fc_bdt": lnd_bdt, "lnd_fc_kl": lnd_kl,
                    "avg_sec_m": demand,
                    "total_closing_stock_kl": 1.0, "total_closing_stock_bdt": 100.0,
                })
    frame = pl.DataFrame(rows, schema={
        "rsl_days": pl.Int64, "exposure_bdt": pl.Float64, "exposure_kl": pl.Float64,
        "lnd_fc_bdt": pl.Float64, "lnd_fc_kl": pl.Float64, "avg_sec_m": pl.Float64,
        "total_closing_stock_kl": pl.Float64, "total_closing_stock_bdt": pl.Float64,
    })
    suggested = frame.select(classification.suggest_status(frame))["suggested_status"]
    applied = classification.annotate(frame.with_columns(suggested.alias("mitigation_status")))
    assert applied["classification_conflict"].sum() == 0
    # Negative control: Good stock is NEVER suggested when rsl_days <= 300 or risk is nonzero/missing/corrupt.
    good_rows = applied.filter(pl.col("mitigation_status") == "RSL>10M_Good stock")
    assert good_rows.height > 0
    assert good_rows.filter(
        (pl.col("rsl_days") <= 300) | pl.col("rsl_days").is_null()
        | (pl.col("exposure_bdt") != 0) | (pl.col("exposure_kl") != 0)
        | (pl.col("lnd_fc_bdt") != 0) | (pl.col("lnd_fc_kl") != 0)
        | (pl.col("avg_sec_m").is_not_null() & (~pl.col("avg_sec_m").is_finite() | (pl.col("avg_sec_m") < 0)))
    ).height == 0


def test_real_history_baseline_conserves_totals_matches_rescue_lm_and_has_zero_conflicts():
    aug_path = ROOT / "history" / "2026_08_24.xlsx"
    sep_path = ROOT / "history" / "2026_09_21.xlsx"
    if not (aug_path.is_file() and sep_path.is_file()):
        pytest.skip("Bundled history workbooks not present")
    aug = pl.read_excel(aug_path.read_bytes(), sheet_id=1, infer_schema_length=0)
    sep = pl.read_excel(sep_path.read_bytes(), sheet_id=1, infer_schema_length=0)
    sep_facts = sep.drop("action_plan", "mitigation_status")
    baseline = build_baseline(sep_facts, previous=aug)

    # Zero self-inflicted conflicts and completely blank initial action_plan on all 27,891 rows.
    assert baseline.height == sep.height
    assert baseline["classification_conflict"].sum() == 0
    assert baseline["action_plan"].null_count() == baseline.height

    # Exact gross Exposure and LND conservation in both units.
    for col in ("exposure_bdt", "exposure_kl", "lnd_fc_bdt", "lnd_fc_kl"):
        raw_sum = sep[col].cast(pl.Float64, strict=False).drop_nulls().sum()
        base_sum = baseline[col].cast(pl.Float64, strict=False).drop_nulls().sum()
        assert base_sum == pytest.approx(raw_sum, rel=1e-12, abs=1e-9), col

    # Exact lm_* alignment with src.rescue.previous_month_plans() using actual report dates.
    from src.io import date as parse_date

    aug_typed = aug.with_columns(parse_date("report_date"))
    sep_date = sep.select(parse_date("report_date"))["report_date"][0]
    aug_date = aug_typed["report_date"][0]
    rescue_lm, lm_date = rescue.previous_month_plans(aug_typed, sep_date)
    assert lm_date == aug_date
    joined = baseline.select("batch_index", "lm_action_plan", "lm_mitigation_status").join(
        rescue_lm.rename({"lm_action_plan": "r_plan", "lm_mitigation_status": "r_status"}),
        on="batch_index", how="left", validate="1:1",
    )
    assert joined["lm_action_plan"].to_list() == joined["r_plan"].to_list()
    # Canonical status matches rescue's raw status after canonical_status().
    canon_rescue = [classification.canonical_status(v) for v in joined["r_status"].to_list()]
    assert joined["lm_mitigation_status"].to_list() == canon_rescue

    # Fresh >10M zero-risk rows with absent avg_sec_m receive Good stock with 0 conflicts
    # while remaining visible in classification_incomplete_inputs.
    absent_demand_good = baseline.filter(
        (pl.col("avg_sec_m").is_null() | (pl.col("avg_sec_m").cast(pl.String).str.strip_chars() == ""))
        & (pl.col("rsl_days").cast(pl.Float64, strict=False) > 300)
        & (pl.col("exposure_bdt").cast(pl.Float64, strict=False) == 0)
        & (pl.col("exposure_kl").cast(pl.Float64, strict=False) == 0)
    )
    assert absent_demand_good.height > 100
    assert (absent_demand_good["mitigation_status"] == "RSL>10M_Good stock").all()
    assert absent_demand_good["classification_conflict"].sum() == 0
    assert absent_demand_good["classification_incomplete_inputs"].all()


def test_october_like_recovery_conserves_all_frozen_measures_and_unblocks_settlement(tmp_path):
    store = Store(tmp_path / "runs", tmp_path / "shared", start_worker=False)
    try:
        ident, run = seed(
            store,
            ("RSL>10M_Good stock", "RSL>10M_Good stock", "RSL>10M_Good stock", "RSL>10M_Good stock", "Actionable"),
            plans=["NPD fresh", "NPD_ will be liquidated", "Near expiry", "Missing BDT", "Sales push"],
            exposure=0.0, volume=0.0, rsl_days=350, accepted_snapshot=True,
        )
        # Craft 5 realistic October rows:
        # 0: >10M absent demand, zero risk -> auto-valid under Policy v3 (0 conflicts)
        # 1: >10M positive exposure -> conflict, suggested Actionable
        # 2: <3M (80d) positive exposure & LND -> conflict, suggested Not actionable
        # 3: >10M missing BDT, zero KL -> conflict, suggested None (Unclassified)
        # 4: untouched Actionable row
        snap = pl.read_parquet(run / "history" / "snapshot.parquet").with_columns(
            pl.Series("avg_sec_m", [None, 0.5, 0.2, 1.0, 2.0], dtype=pl.Float64),
            pl.Series("rsl_days", [400, 340, 80, 380, 150], dtype=pl.Int64),
            pl.Series("exposure_bdt", [0.0, 12500.5, 4300.25, None, 9800.0], dtype=pl.Float64),
            pl.Series("exposure_kl", [0.0, 0.25, 0.15, 0.0, 0.4], dtype=pl.Float64),
            pl.Series("lnd_fc_bdt", [0.0, 0.0, 4300.25, None, 1200.0], dtype=pl.Float64),
            pl.Series("lnd_fc_kl", [0.0, 0.0, 0.15, 0.0, 0.05], dtype=pl.Float64),
            pl.Series("total_closing_stock_bdt", [5000.0, 20000.0, 4300.25, None, 15000.0], dtype=pl.Float64),
        )
        snap.write_parquet(run / "history" / "snapshot.parquet")
        snap.write_excel(run / "history" / "snapshot.xlsx", worksheet="Sheet1", float_precision=15)
        (run / "accepted-plan.xlsx").write_bytes(b"october-sales-upload")
        store.update(ident, plan_state="plan_uploaded",
                     plan_upload={"time": "2026-10-15T10:00:00+00:00", "revision": "oct-upload",
                                  "uploader": "sales", "filename": "oct.xlsx", "checks": {}})

        # Live run card diagnostics, conflicts_check, and settlement_check must agree exactly.
        meta = store.get(ident)
        cc = store.cycle.conflicts_check(ident)
        sc = store.cycle.settlement_check(ident)
        assert meta["classification"]["conflicts"] == cc["conflicts"] == sc["conflicts"] == 3
        assert meta["classification"]["conflict_bdt"] == pytest.approx(16800.75)
        assert meta["classification"]["conflict_kl"] == pytest.approx(0.40)
        by_key = {r["batch_index"]: r for r in cc["rows"]}
        assert "item-0-0-0" not in by_key  # absent-demand >10M auto-valid!
        assert by_key["item-1-0-0"]["suggested_status"] == "Actionable"
        assert by_key["item-2-0-0"]["suggested_status"] == "Not actionable"
        assert by_key["item-3-0-0"]["suggested_status"] is None

        before_totals = {
            col: snap[col].drop_nulls().sum()
            for col in ("exposure_bdt", "exposure_kl", "lnd_fc_bdt", "lnd_fc_kl",
                        "total_closing_stock_bdt", "total_closing_stock_kl")
        }
        decisions = {
            "item-1-0-0": {"status": "Actionable", "reason": "Positive exposure"},
            "item-2-0-0": {"status": "Not actionable", "reason": "Under 90 days RSL"},
            "item-3-0-0": {"status": None, "reason": "Missing DB landing value"},
        }
        with patch.object(store.cycle, "rebuild", side_effect=fake_rebuild):
            updated = store.cycle.resolve_conflicts(ident, cc["revision"], decisions, "Analyst")

        assert updated["plan_state"] == "plan_uploaded"
        assert updated["plan_upload"]["filename"] == "oct.xlsx"
        assert (run / "accepted-plan.xlsx").read_bytes() == b"october-sales-upload"
        assert updated["classification"]["conflicts"] == 0
        assert updated["classification"]["unclassified"] == 1
        after = pl.read_parquet(run / "history" / "snapshot.parquet")
        assert after["mitigation_status"].to_list() == [
            "RSL>10M_Good stock", "Actionable", "Not actionable", None, "Actionable",
        ]
        assert after["action_plan"].to_list() == [
            "NPD fresh", "NPD_ will be liquidated", "Near expiry", "Missing BDT", "Sales push",
        ]
        for col, expected in before_totals.items():
            assert after[col].drop_nulls().sum() == pytest.approx(expected, rel=1e-12, abs=1e-9), col
        audit = json.loads((run / "plan-audit.json").read_text())
        assert audit["source"] == "in_app"
        assert len(audit["decisions"]) == 3
        assert (run / "decision-history" / f"{updated['accepted_revision']}.json").is_file()

        # Settlement now unblocks cleanly.
        sc_after = store.cycle.settlement_check(ident)
        assert sc_after["conflicts"] == 0
        settled = store.cycle.settle(ident, {**sc_after, "confirm": True}, "Analyst")
        assert settled["plan_state"] == "settled"
    finally:
        store.close()


def test_provisional_in_app_resolution_and_concurrent_revision_guard(tmp_path):
    store = Store(tmp_path / "runs", tmp_path / "shared", start_worker=False)
    try:
        ident, run = seed(store, ("RSL>10M_Good stock", "RSL>10M_Good stock"),
                          plans=[None, None], exposure=15.0, volume=0.3, rsl_days=120, accepted_snapshot=True)
        first = store.cycle.conflicts_check(ident)
        assert first["plan_state"] == "provisional" and first["conflicts"] == 2
        with patch.object(store.cycle, "rebuild", side_effect=fake_rebuild):
            mid = store.cycle.resolve_conflicts(
                ident, first["revision"],
                {"item-0-0-0": {"status": "Actionable", "reason": "Partial resolve"}},
                "ReviewerA",
            )
        assert mid["plan_state"] == "provisional"
        assert mid["classification"]["conflicts"] == 1
        assert not (run / "accepted-plan.xlsx").exists()
        # Concurrent reviewer holding the old revision fails loudly without mutating anything.
        before_bytes = (run / "history" / "snapshot.parquet").read_bytes()
        with pytest.raises(RunError, match="changed while you were reviewing"):
            store.cycle.resolve_conflicts(
                ident, first["revision"],
                {"item-1-0-0": {"status": "Incorrect Stock", "reason": "Stale reviewer"}},
                "ReviewerB",
            )
        assert (run / "history" / "snapshot.parquet").read_bytes() == before_bytes
        # Fresh check + download reflects the provisional resolution.
        content = returned(store, ident)
        recheck = check(store, ident, content)
        by_key = {r["batch_index"]: r for r in recheck["review"]}
        assert "item-0-0-0" not in by_key
        assert by_key["item-1-0-0"]["classification_conflict"] is True
    finally:
        store.close()
