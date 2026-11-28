"""
ResilMap 2.0 - Step 3a: explainable risk index.

Wraps the EXISTING risk engine (backend/risk_engine/*). It never changes how a score
is calculated: every score returned here is the engine's own number, and every call
re-checks that the listed components multiply back to that number.

    R = H x E x V x D, clipped to 0-100        (formula version "risk-index-v1")

H hazard severity (0-100) | E exposure (0-1) | V vulnerability (0-1) | D dependency factor (>= 1)

The result is a RELATIVE risk index. It is not a calibrated estimate of failure.
Only the standard library, pandas and risk_engine are needed (no web framework).
"""
from functools import lru_cache
from pathlib import Path

import pandas as pd

from risk_engine.asset_context import get_asset_context
from risk_engine.dependency import BASELINE_DEPENDENCY, get_baseline_dependency_factor
from risk_engine.exposure import BASELINE_EXPOSURE, get_baseline_exposure
from risk_engine.risk_engine import calculate_risk
from risk_engine.vulnerability import get_asset_vulnerability

SCHEMA_VERSION = "1.0"
FORMULA_VERSION = "risk-index-v1"
FORMULA = "R = H x E x V x D, clipped to 0-100"
SCALE_NOTE = "0-100 relative risk index; not a calibrated estimate of failure"
SUPPORTED_HAZARDS = ("Heat", "Flood", "Geomagnetic")
SCORED_ASSET_TYPES = set(BASELINE_EXPOSURE)  # Hospital, Power Station, Substation

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ASSETS_NORMALIZED = PROJECT_ROOT / "data" / "normalized" / "assets_normalized.csv"

PROVENANCE_BY_DATA_KIND = {"modelled": "model_derived", "forecast": "forecast",
                           "observation": "live", "sample": "assumed"}


class UnscoredAssetError(ValueError):
    """The asset type has no vulnerability/exposure tables, so no score is produced."""


# ---------------------------------------------------------------- core arithmetic
def risk_from_components(h, e, v, d):
    """Same final step as risk_engine.calculate_risk: product, clipped to 0-100, 2 d.p."""
    return round(float(min(max(h * e * v * d, 0), 100)), 2)


def classify(score):
    """Same bands as services.risk_service.classify_risk (kept in sync by a test)."""
    if score <= 25:
        return "Low"
    if score <= 50:
        return "Moderate"
    if score <= 75:
        return "High"
    return "Critical"


def combine_index(scores):
    """Same arithmetic as services.risk_service.combine_risks: 1 - prod(1 - r/100).
    A heuristic way to merge per-hazard indices; the result is still an index."""
    p = 1.0
    for s in scores:
        p *= 1 - min(max(s, 0), 100) / 100
    return round((1 - p) * 100, 2)


# ---------------------------------------------------------------- hazard inputs
def hazards_from_scenario(sliders):
    """{'Flood': 62, 'Heat': 10, ...} typed in by a user/preset -> hazard list (ASSUMED inputs)."""
    out = []
    for name, severity in sliders.items():
        out.append({"hazard_type": name.capitalize(), "severity": float(severity),
                    "provenance": {"provenance_type": "assumed", "source": "scenario input (slider/preset)",
                                   "data_kind": "scenario", "is_fallback": False}})
    return out


def hazards_from_snapshot(snapshot):
    """Step 2 hazard snapshot -> hazard list that keeps source, data kind and fallback status."""
    r = snapshot["retrieval"]
    out = []
    for ev in snapshot["hazards"]:
        out.append({"hazard_type": ev["hazard_type"].capitalize(), "severity": float(ev["severity"]),
                    "provenance": {
                        "provenance_type": PROVENANCE_BY_DATA_KIND.get(ev["data_kind"], "assumed"),
                        "source": ev["source"], "data_kind": ev["data_kind"],
                        "hazard_id": ev["hazard_id"], "observed_at": ev["observed_at"],
                        "retrieval_status": ev["retrieval_status"], "is_fallback": r["is_fallback"],
                        "banner": r["banner"]}})
    return out


# ---------------------------------------------------------------- components
def _component(name, value, provenance_type, formula, inputs, notes=None):
    return {"name": name, "value": value, "provenance_type": provenance_type,
            "formula": formula, "inputs": inputs, "notes": notes or []}


def exposure_component(asset_type, asset_id=None, capacity_known=True):
    value = get_baseline_exposure(asset_type, asset_id)
    base = BASELINE_EXPOSURE.get(asset_type, 0.50)
    notes = ["No geographic exposure (flood zone, elevation, drainage) is modelled; exposure depends only "
             "on asset type and capacity."]
    if asset_id is None:
        return _component("exposure", value, "assumed", "per-type baseline", {"baseline": base}, notes)
    rank = get_asset_context(asset_id)["capacity_rank"]
    inputs = {"baseline": base, "capacity_rank": round(rank, 4),
              "multiplier": round(0.90 + 0.20 * rank, 4),
              "capacity_rank_basis": "source capacity" if capacity_known else "tie rank (capacity unknown)"}
    if not capacity_known:
        notes.append("Capacity is unknown in the source (recorded as 0), so this asset is not "
                     "differentiated by size.")
    return _component("exposure", value, "assumed", "baseline x (0.90 + 0.20 x capacity_rank)", inputs, notes)


def vulnerability_component(asset_type, hazard_type):
    value = get_asset_vulnerability(asset_type, hazard_type)
    return _component("vulnerability", value, "assumed", "baseline table: asset type x hazard type",
                      {"asset_type": asset_type, "hazard_type": hazard_type},
                      ["MVP baseline assumption; not calibrated against failure data."])


def dependency_component(asset_type, asset_id=None):
    value = get_baseline_dependency_factor(asset_type, asset_id)
    base = BASELINE_DEPENDENCY.get(asset_type, 1.00)
    fallback = _component("dependency", value, "assumed", "per-type baseline",
                          {"baseline": base},
                          ["No link data for this asset, so a per-type baseline is used, not an asset-specific value."])
    if asset_id is None:
        return fallback
    ctx = get_asset_context(asset_id)
    note = "Links are proximity-based inferences (<= 5 km), not confirmed feeder connections."
    if asset_type == "Substation" and ctx["served_norm"] is not None:
        strength = ctx["strength_norm"] or 0.0
        return _component("dependency", value, "inferred",
                          "1.0 + 0.40 x served_norm + 0.10 x strength_norm",
                          {"served_norm": round(ctx["served_norm"], 4), "strength_norm": round(strength, 4)}, [note])
    if asset_type == "Hospital" and ctx["strength_norm"] is not None:
        single = 0.05 if ctx["supply_links"] == 1 else 0.0
        return _component("dependency", value, "inferred",
                          "1.0 + 0.20 x strength_norm + 0.05 if only one supply link",
                          {"strength_norm": round(ctx["strength_norm"], 4), "supply_links": ctx["supply_links"],
                           "single_link_penalty": single}, [note])
    return fallback


def explain_components(asset_type, hazard_type, severity, asset_id=None, capacity_known=True,
                       hazard_provenance=None):
    """Full breakdown for one asset and one hazard. Pure and deterministic."""
    if asset_type not in SCORED_ASSET_TYPES:
        raise UnscoredAssetError(f"asset type {asset_type!r} has no risk tables; it is not scored")
    if hazard_type not in SUPPORTED_HAZARDS:
        raise ValueError(f"unsupported hazard {hazard_type!r}; use one of {SUPPORTED_HAZARDS}")

    score = calculate_risk(asset_type, hazard_type, severity, asset_id)  # the engine's own number
    exposure = exposure_component(asset_type, asset_id, capacity_known)
    vulnerability = vulnerability_component(asset_type, hazard_type)
    dependency = dependency_component(asset_type, asset_id)
    hazard = _component("hazard_severity", severity,
                        (hazard_provenance or {}).get("provenance_type", "assumed"),
                        "0-100 severity input", {}, [])
    hazard["evidence"] = hazard_provenance or {}

    e, v, d = exposure["value"], vulnerability["value"], dependency["value"]
    product = severity * e * v * d
    recomputed = risk_from_components(severity, e, v, d)

    def cf(change, h=severity, vv=v, dd=d, kind="simulated"):
        s = risk_from_components(h, e, vv, dd)
        return {"change": change, "risk_score": s, "delta": round(s - score, 2), "provenance_type": kind,
                "level": classify(s)}

    return {
        "hazard_type": hazard_type, "severity": severity,
        "risk_score": score, "level": classify(score),
        "components": {"hazard": hazard, "exposure": exposure,
                       "vulnerability": vulnerability, "dependency": dependency},
        "reconciliation": {"formula": FORMULA, "product": round(product, 6), "clipped": product > 100 or product < 0,
                           "recomputed_score": recomputed, "matches_engine": recomputed == score},
        "dependency_uplift_points": round(score - risk_from_components(severity, e, v, 1.0), 2),
        "counterfactuals": [
            cf(f"hazard severity halved ({severity:g} -> {severity / 2:g})", h=severity / 2),
            cf("dependency factor set to 1.0 (no dependency uplift)", dd=1.0),
            cf("vulnerability reduced by 20% (illustrative; the size of the effect is an assumption)", vv=v * 0.8),
        ],
        "summary": (f"{hazard_type}: severity {severity:g} x exposure {e:g} x vulnerability {v:g} x "
                    f"dependency {d:g} = {score:g} ({classify(score)})"),
    }


# ---------------------------------------------------------------- asset level
@lru_cache(maxsize=8)
def _table_cached(path_str, mtime):
    return pd.read_csv(path_str).set_index("asset_id", drop=False)


def _row_to_dict(row):
    return {k: (None if pd.isna(v) else (v.item() if hasattr(v, "item") else v)) for k, v in row.items()}


def load_asset(asset_id, path=ASSETS_NORMALIZED):
    """Real asset from assets_normalized.csv; illustrative ones from scenario_assets.csv
    (those are found so they can be refused clearly, not reported as 'unknown')."""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"{path.name} not found. Run: python scripts/normalize_data.py")
    for candidate in (path, path.with_name("scenario_assets.csv")):
        if candidate.exists():
            table = _table_cached(str(candidate), candidate.stat().st_mtime)
            if asset_id in table.index:
                return _row_to_dict(table.loc[asset_id])
    raise KeyError(asset_id)


def _missing_data(asset, hazards, dep_component):
    missing = [
        "Operational status (backup power, fuel, staffing) is unknown; none is assumed here.",
        "Geographic exposure (flood zone, elevation, drainage) is not part of the score.",
    ]
    if asset["latitude"] is None or asset["longitude"] is None:
        missing.append("No coordinates: this asset cannot be mapped or checked against a hazard footprint.")
    if asset["asset_type"] == "Hospital" and asset["capacity_value"] is None:
        missing.append("Hospital capacity (beds) is unknown, so exposure is not size-adjusted.")
    if dep_component["provenance_type"] == "assumed":
        missing.append("No linked supply data: the dependency factor is a per-type baseline.")
    else:
        missing.append("Supply links are proximity-based inferences, not confirmed connections.")
    notes = str(asset.get("data_quality_notes") or "")
    if "duplicate_name" in notes:
        missing.append("Another hospital shares this name; the current engine matches link statistics "
                       "by NAME, so dependency numbers may mix the two records.")
    for h in hazards:
        p = h["provenance"]
        if p.get("is_fallback"):
            missing.append(f"{h['hazard_type']} input comes from a fallback source: {p.get('banner')}")
        elif p.get("data_kind") == "scenario":
            missing.append(f"{h['hazard_type']} severity is a scenario input, not a measurement.")
        elif p.get("data_kind") in ("modelled", "forecast"):
            missing.append(f"{h['hazard_type']} severity derives from {p['data_kind']} values "
                           "(not ground-sensor readings).")
    return missing


def explain_asset_risk(asset_id, hazards, assets_path=ASSETS_NORMALIZED):
    """hazards: list from hazards_from_scenario() or hazards_from_snapshot()."""
    asset = load_asset(asset_id, assets_path)
    if asset["asset_type"] not in SCORED_ASSET_TYPES:
        raise UnscoredAssetError(f"{asset_id}: asset type {asset['asset_type']!r} is not scored "
                                 "(scenario/illustrative assets have no risk tables)")
    capacity_known = asset["capacity_value"] is not None
    active = [h for h in hazards if h["severity"] > 0]
    inactive = [h["hazard_type"] for h in hazards if h["severity"] <= 0]

    per_hazard = [explain_components(asset["asset_type"], h["hazard_type"], h["severity"], asset_id,
                                     capacity_known, h["provenance"]) for h in active]
    scores = [p["risk_score"] for p in per_hazard]
    combined = combine_index(scores) if scores else 0.0
    dep = per_hazard[0]["components"]["dependency"] if per_hazard else dependency_component(
        asset["asset_type"], asset_id)

    mix = {}
    for p in per_hazard:
        for c in p["components"].values():
            mix[c["provenance_type"]] = mix.get(c["provenance_type"], 0) + 1

    return {
        "schema_version": SCHEMA_VERSION, "formula_version": FORMULA_VERSION, "formula": FORMULA,
        "asset": {k: asset.get(k) for k in ("asset_id", "name", "asset_type", "sector", "latitude", "longitude",
                                            "data_quality", "data_quality_notes", "status_known",
                                            "criticality", "criticality_basis", "source")},
        "risk": {"score": combined, "level": classify(combined), "scale": SCALE_NOTE,
                 "combination": ("single hazard" if len(scores) == 1 else
                                 "heuristic merge of per-hazard indices: 1 - prod(1 - r/100)") if scores
                                else "no active hazard",
                 "per_hazard_scores": {p["hazard_type"]: p["risk_score"] for p in per_hazard}},
        "hazards": per_hazard,
        "inactive_hazards": inactive,
        "evidence_mix": mix,
        "missing_data": _missing_data(asset, active, dep),
        "uncertainty_notes": [
            "Baseline exposure, vulnerability and dependency tables are MVP assumptions, not calibrated values.",
            "No confidence percentage is given: there is no statistical basis for one.",
        ],
        "summary_lines": [p["summary"] for p in per_hazard]
                         + ([f"Combined index: {combined:g} ({classify(combined)})"] if len(scores) > 1 else []),
    }
