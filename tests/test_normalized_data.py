"""
Step 1 acceptance tests for the normalized data.
Run from the project root, after `python scripts/normalize_data.py`:
    python -m pytest tests/test_normalized_data.py -q      (if pytest is installed)
    python tests/test_normalized_data.py                   (no pytest needed)
"""
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
N = ROOT / "data" / "normalized"

SECTORS = {"healthcare", "energy", "water", "telecom", "public_safety", "transport"}
EVIDENCE = {"verified", "inferred", "scenario"}


def load():
    a = pd.read_csv(N / "assets_normalized.csv")
    e = pd.read_csv(N / "dependency_edges.csv")
    sa = pd.read_csv(N / "scenario_assets.csv")
    se = pd.read_csv(N / "scenario_edges.csv")
    return a, e, sa, se


def test_asset_ids_unique_and_complete():
    a, _, sa, _ = load()
    assert a.asset_id.is_unique
    assert len(a) == 1296, "all existing assets must be kept, none silently dropped"
    assert not set(a.asset_id) & set(sa.asset_id), "scenario ids must not collide with real ids"


def test_every_asset_has_provenance_and_quality():
    a, _, sa, _ = load()
    for df in (a, sa):
        for col in ("source", "data_quality", "sector", "asset_type", "name"):
            assert df[col].notna().all() and (df[col].astype(str).str.len() > 0).all(), col
        assert set(df.sector) <= SECTORS
        assert (df.status_known == False).all(), "no operational status data exists"  # noqa: E712


def test_missing_coordinates_are_flagged_not_hidden():
    a, _, _, _ = load()
    missing = a[a.latitude.isna() | a.longitude.isna()]
    assert len(missing) > 0
    assert (missing.data_quality == "missing_coordinates").all()
    ok = a[a.latitude.notna() & a.longitude.notna()]
    assert (ok.data_quality != "missing_coordinates").all()


def test_scenario_assets_are_clearly_labelled():
    _, _, sa, _ = load()
    assert (sa.data_quality == "scenario_illustrative").all()
    assert (sa.location_basis == "illustrative").all()


def test_edges_have_no_dangling_endpoints():
    a, e, sa, se = load()
    ids = set(a.asset_id) | set(sa.asset_id)
    for df in (e, se):
        assert df.from_asset_id.isin(ids).all()
        assert df.to_asset_id.isin(ids).all()


def test_edge_ids_unique():
    _, e, _, se = load()
    all_ids = list(e.edge_id) + list(se.edge_id)
    assert len(all_ids) == len(set(all_ids))


def test_evidence_status_valid_and_honest():
    _, e, _, se = load()
    assert set(e.evidence_status) <= EVIDENCE and set(se.evidence_status) <= EVIDENCE
    assert (e.evidence_status == "inferred").all(), "proximity links must be 'inferred'"
    assert (e.evidence_status != "verified").all(), "no authoritative evidence exists for 'verified'"
    assert (se.evidence_status == "scenario").all()


def test_proximity_edges_are_labelled_as_such():
    _, e, _, _ = load()
    assert e.strength.isin([0.7, 1.0]).all()
    assert (e.distance_km <= 5.0).all()
    assert e.notes.str.contains("NOT a confirmed").all()


def test_edges_reference_real_asset_types():
    a, e, _, _ = load()
    types = a.set_index("asset_id").asset_type
    assert (types[e.from_asset_id].values == "Substation").all()
    assert (types[e.to_asset_id].values == "Hospital").all()


def test_edge_counts_reconcile_with_source():
    import json
    rep = json.loads((N / "normalization_report.json").read_text())
    assert rep["edges_total"] + len(rep["unresolved_links"]) == rep["source_links_total"]


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print("PASS", fn.__name__)
    print(f"\n{len(fns)} tests passed")
