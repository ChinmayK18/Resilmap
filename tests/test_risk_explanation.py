"""
Step 3a acceptance tests: explainable risk. Offline; reads data/normalized and data/processed.
    python tests/test_risk_explanation.py
    python -m pytest tests/test_risk_explanation.py -q      (if pytest is installed)
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import pandas as pd  # noqa: E402

from risk_engine.risk_engine import calculate_risk  # noqa: E402
from services import hazard_ingestion as hi  # noqa: E402
from services import risk_explanation_service as rx  # noqa: E402

ASSETS = pd.read_csv(ROOT / "data" / "normalized" / "assets_normalized.csv")
FLOOD62 = rx.hazards_from_scenario({"flood": 62})
ALL_HAZARDS = rx.hazards_from_scenario({"heat": 40, "flood": 62, "geomagnetic": 30})


def strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield str(k)
            yield from strings(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from strings(v)


def test_same_inputs_give_same_output():
    a = rx.explain_asset_risk("SUB_1", ALL_HAZARDS)
    b = rx.explain_asset_risk("SUB_1", ALL_HAZARDS)
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def test_hand_calculated_fixture():
    # Hospital, flood severity 40, no asset-specific data:
    # 40 x 0.70 (baseline exposure) x 0.85 (flood vulnerability) x 1.10 (baseline dependency) = 26.18
    out = rx.explain_components("Hospital", "Flood", 40.0)
    assert out["risk_score"] == 26.18 and out["level"] == "Moderate"
    c = out["components"]
    assert (c["exposure"]["value"], c["vulnerability"]["value"], c["dependency"]["value"]) == (0.70, 0.85, 1.10)
    assert out["reconciliation"]["matches_engine"] is True


def test_components_reconcile_to_engine_for_every_asset_and_hazard():
    checked = 0
    for r in ASSETS.itertuples():
        for hazard in rx.SUPPORTED_HAZARDS:
            out = rx.explain_components(r.asset_type, hazard, 62.0, r.asset_id,
                                        capacity_known=pd.notna(r.capacity_value))
            rec = out["reconciliation"]
            assert rec["matches_engine"], (r.asset_id, hazard, rec)
            assert out["risk_score"] == calculate_risk(r.asset_type, hazard, 62.0, r.asset_id)
            c = out["components"]
            product = 62.0 * c["exposure"]["value"] * c["vulnerability"]["value"] * c["dependency"]["value"]
            assert abs(product - rec["product"]) < 1e-4
            checked += 1
    assert checked == 1296 * 3


def test_dependency_derivation_inputs_reproduce_the_factor():
    for aid, kind in (("SUB_1", "Substation"), ("HOS_2", "Hospital")):
        dep = rx.dependency_component(kind, aid)
        i = dep["inputs"]
        if kind == "Substation":
            expected = round(1.0 + 0.40 * i["served_norm"] + 0.10 * i["strength_norm"], 4)
        else:
            expected = round(1.0 + 0.20 * i["strength_norm"] + i["single_link_penalty"], 4)
        assert abs(dep["value"] - expected) < 2e-4, (aid, dep["value"], expected)
        assert dep["provenance_type"] == "inferred"


def test_no_probability_wording():
    for hazards in (FLOOD62, ALL_HAZARDS):
        for aid in ("SUB_1", "HOS_2", "PWR_NPCIL_TARAPUR_U1"):
            text = " ".join(strings(rx.explain_asset_risk(aid, hazards))).lower()
            for banned in ("probab", "likelihood", "chance of"):
                assert banned not in text, (aid, banned)


def test_what_if_cases_use_the_same_engine():
    out = rx.explain_components("Substation", "Flood", 62.0, "SUB_1")
    half = out["counterfactuals"][0]
    assert half["risk_score"] == calculate_risk("Substation", "Flood", 31.0, "SUB_1")
    assert half["provenance_type"] == "simulated" and half["delta"] < 0
    no_dep = out["counterfactuals"][1]
    assert no_dep["delta"] == -out["dependency_uplift_points"]
    assert "illustrative" in out["counterfactuals"][2]["change"]


def test_missing_data_is_listed_not_hidden():
    no_coords = ASSETS[ASSETS.latitude.isna()].iloc[0].asset_id
    m = rx.explain_asset_risk(no_coords, FLOOD62)["missing_data"]
    assert any("No coordinates" in x for x in m)
    unknown_cap = ASSETS[(ASSETS.asset_type == "Hospital") & ASSETS.capacity_value.isna()].iloc[0].asset_id
    out = rx.explain_asset_risk(unknown_cap, FLOOD62)
    assert any("capacity" in x.lower() for x in out["missing_data"])
    assert any("not differentiated" in n for n in out["hazards"][0]["components"]["exposure"]["notes"])
    known_cap = ASSETS[(ASSETS.asset_type == "Hospital") & ASSETS.capacity_value.notna()].iloc[0].asset_id
    exp_notes = rx.explain_asset_risk(known_cap, FLOOD62)["hazards"][0]["components"]["exposure"]["notes"]
    assert not any("not differentiated" in n for n in exp_notes)
    for aid in ("SUB_1", unknown_cap):
        m = rx.explain_asset_risk(aid, FLOOD62)["missing_data"]
        assert any("Operational status" in x for x in m) and any("Geographic exposure" in x for x in m)


def test_duplicate_name_hospital_is_flagged():
    dup = ASSETS[ASSETS.data_quality_notes.fillna("").str.contains("duplicate_name")].iloc[0].asset_id
    m = rx.explain_asset_risk(dup, FLOOD62)["missing_data"]
    assert any("shares this name" in x for x in m)


def test_scenario_inputs_are_labelled_assumed():
    out = rx.explain_asset_risk("SUB_1", FLOOD62)
    h = out["hazards"][0]["components"]["hazard"]
    assert h["provenance_type"] == "assumed" and h["evidence"]["data_kind"] == "scenario"
    assert any("scenario input" in x for x in out["missing_data"])
    assert out["evidence_mix"]["assumed"] >= 3


def test_fallback_hazard_evidence_is_carried_into_the_explanation():
    def down():
        raise OSError("offline")
    snap = hi.HazardService(fetchers=[("Open-Meteo", down)]).get_current()   # -> sample fixture
    hazards = rx.hazards_from_snapshot(snap)
    assert {h["hazard_type"] for h in hazards} == {"Heat", "Flood"}
    out = rx.explain_asset_risk("SUB_1", hazards)
    ev = out["hazards"][0]["components"]["hazard"]["evidence"]
    assert ev["is_fallback"] is True and ev["retrieval_status"] == "fallback_fixture" and ev["data_kind"] == "sample"
    assert any("fallback source" in x for x in out["missing_data"])


def test_live_modelled_hazard_is_labelled_model_derived():
    raw = {"provider": "Open-Meteo", "data_kind": "modelled", "observed_at": "2026-11-28T10:00:00+05:30",
           "valid_from": None, "valid_to": None, "temperature_c": 31.0, "precipitation_mm": 24.8,
           "humidity_percent": 80, "wind_speed_kmh": 10, "weather_code": 3, "precipitation_basis": "test"}
    snap = hi.HazardService(fetchers=[("Open-Meteo", lambda: raw)]).get_current()
    out = rx.explain_asset_risk("SUB_1", rx.hazards_from_snapshot(snap))   # heat 0 is inactive, flood 62
    assert out["inactive_hazards"] == ["Heat"] and len(out["hazards"]) == 1
    ev = out["hazards"][0]["components"]["hazard"]
    assert ev["provenance_type"] == "model_derived" and ev["value"] == 62.0
    assert any("modelled" in x and "not ground-sensor" in x for x in out["missing_data"])


def test_combined_index_is_labelled_a_heuristic():
    out = rx.explain_asset_risk("SUB_1", ALL_HAZARDS)
    assert "heuristic" in out["risk"]["combination"]
    scores = list(out["risk"]["per_hazard_scores"].values())
    assert out["risk"]["score"] == rx.combine_index(scores) and out["risk"]["score"] >= max(scores)
    assert rx.explain_asset_risk("SUB_1", FLOOD62)["risk"]["combination"] == "single hazard"
    assert rx.explain_asset_risk("SUB_1", rx.hazards_from_scenario({"flood": 0}))["risk"]["score"] == 0.0


def test_scenario_assets_are_refused_not_scored():
    try:
        rx.explain_asset_risk("SCN_WTR_1", FLOOD62)
    except rx.UnscoredAssetError:
        pass
    else:
        raise AssertionError("illustrative asset must not receive a risk score")
    try:
        rx.explain_asset_risk("NOPE_1", FLOOD62)
    except KeyError:
        pass
    else:
        raise AssertionError("unknown asset must raise KeyError")


def test_level_bands_and_sync_with_existing_service():
    for score, level in ((0, "Low"), (25, "Low"), (25.01, "Moderate"), (50, "Moderate"),
                         (50.01, "High"), (75, "High"), (75.01, "Critical"), (100, "Critical")):
        assert rx.classify(score) == level, (score, level)
    try:
        from services.risk_service import classify_risk, combine_risks
    except ImportError:
        print("  (SKIP comparison with services.risk_service: web framework not installed here)")
        return
    for s in (0, 10, 25, 25.5, 50, 63.7, 75, 80, 100):
        assert classify_risk(s) == rx.classify(s)
    assert combine_risks([60, 60]) == rx.combine_index([60, 60]) == 84.0


def test_unsupported_hazard_and_type_are_rejected():
    for args in (("Hospital", "Earthquake", 10.0), ("Pumping Station", "Flood", 10.0)):
        try:
            rx.explain_components(*args)
        except (ValueError, rx.UnscoredAssetError):
            continue
        raise AssertionError(args)


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print("PASS", fn.__name__)
    print(f"\n{len(fns)} tests passed")
