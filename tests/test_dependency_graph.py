"""
Step 3b acceptance tests: typed dependency graph. Offline; reads data/normalized.
    python tests/test_dependency_graph.py
    python -m pytest tests/test_dependency_graph.py -q      (if pytest is installed)
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import pandas as pd  # noqa: E402

from services.dependency_graph_service import GraphValidationError, build_graph, load_graph  # noqa: E402


# ---------------------------------------------------------------- small helpers for synthetic graphs
def assets(*ids):
    return pd.DataFrame([{"asset_id": i, "name": i, "asset_type": "X", "sector": "energy", "latitude": 1.0,
                          "longitude": 1.0, "data_quality": "ok", "source": "test"} for i in ids])


def edges(*triples):
    rows = []
    for n, (f, t, ev) in enumerate(triples):
        rows.append({"edge_id": f"e{n}", "from_asset_id": f, "to_asset_id": t, "dependency_type": "power_supply",
                     "direction": "from_to", "impact_rule": "r", "evidence_status": ev, "source": "test",
                     "confidence": "low"})
    return pd.DataFrame(rows)


def rejects(fn):
    try:
        fn()
    except GraphValidationError:
        return
    raise AssertionError("expected GraphValidationError")


# ---------------------------------------------------------------- validation
def test_rejects_dangling_endpoints():
    rejects(lambda: build_graph(assets("A", "B"), edges(("A", "Z", "inferred"))))
    rejects(lambda: build_graph(assets("A", "B"), edges(("Z", "B", "inferred"))))


def test_rejects_invalid_evidence_status_and_self_loops_and_duplicates():
    rejects(lambda: build_graph(assets("A", "B"), edges(("A", "B", "confirmed"))))
    rejects(lambda: build_graph(assets("A", "B"), edges(("A", "A", "inferred"))))
    dup = edges(("A", "B", "inferred"), ("B", "A", "inferred"))
    dup.loc[1, "edge_id"] = dup.loc[0, "edge_id"]
    rejects(lambda: build_graph(assets("A", "B"), dup))
    rejects(lambda: build_graph(assets("A", "A"), edges(("A", "A", "inferred"))))   # duplicate asset id


def test_verified_edge_must_name_a_source_and_strength_must_be_in_range():
    e = edges(("A", "B", "verified"))
    e.loc[0, "source"] = None
    rejects(lambda: build_graph(assets("A", "B"), e))
    e2 = edges(("A", "B", "inferred"))
    e2["strength"] = 1.5
    rejects(lambda: build_graph(assets("A", "B"), e2))


def test_rejects_missing_columns():
    rejects(lambda: build_graph(assets("A", "B"), edges(("A", "B", "inferred")).drop(columns=["evidence_status"])))
    rejects(lambda: build_graph(assets("A", "B").drop(columns=["sector"]), edges(("A", "B", "inferred"))))


# ---------------------------------------------------------------- traversal
def test_known_graph_gives_expected_tiers_and_paths():
    g = build_graph(assets("A", "B", "C", "D"),
                    edges(("A", "B", "inferred"), ("A", "C", "scenario"), ("B", "D", "inferred"), ("C", "D", "inferred")))
    found = {f["asset_id"]: f for f in g.downstream("A")}
    assert {k: v["tier"] for k, v in found.items()} == {"B": 1, "C": 1, "D": 2}
    assert found["D"]["path"][0] == "A" and found["D"]["path"][-1] == "D" and len(found["D"]["edge_ids"]) == 2
    paths = g.simple_paths("A", "D")
    assert sorted(p["path"] for p in paths) == [["A", "B", "D"], ["A", "C", "D"]]
    weakest = {tuple(p["path"]): p["weakest_evidence"] for p in paths}
    assert weakest[("A", "B", "D")] == "inferred" and weakest[("A", "C", "D")] == "scenario"
    assert [f["asset_id"] for f in g.downstream("A", max_depth=1)] == ["B", "C"]


def test_cycles_terminate():
    g = build_graph(assets("A", "B", "C"),
                    edges(("A", "B", "inferred"), ("B", "C", "inferred"), ("C", "A", "inferred")))
    found = g.downstream("A")
    assert [(f["asset_id"], f["tier"]) for f in found] == [("B", 1), ("C", 2)]
    assert [p["path"] for p in g.simple_paths("A", "C")] == [["A", "B", "C"]]
    assert g.simple_paths("A", "A") == []


# ---------------------------------------------------------------- the real data
def test_real_graph_loads_with_expected_shape():
    g = load_graph()
    s = g.summary()
    assert s["nodes"] == 1296 + 3 and s["edges"] == 377 + 5 and s["scenario_nodes"] == 3
    assert s["edges_by_evidence_status"] == {"inferred": 377, "scenario": 5}


def test_edge_type_and_evidence_status_are_preserved():
    g = load_graph()
    e = g.edge("E_SUB_1_HOS_2")
    assert (e["dependency_type"], e["evidence_status"], e["strength"], e["confidence"]) == \
        ("power_supply", "inferred", 1.0, "low")
    assert "NOT a confirmed" in e["notes"] and e["is_scenario"] is False
    s = g.edge("S_WTR_HOSP")
    assert s["dependency_type"] == "water_supply" and s["evidence_status"] == "scenario" and s["is_scenario"] is True


def test_no_edge_is_verified_in_the_real_data():
    assert all(e["evidence_status"] != "verified" for e in load_graph().edges)


def test_scenario_data_can_be_excluded_and_filtered():
    real = load_graph(include_scenario=False)
    assert real.summary()["nodes"] == 1296 and real.summary()["edges"] == 377
    assert all(not e["is_scenario"] for e in real.edges)
    sc = load_graph().to_dict(evidence_status="scenario")
    assert {e["evidence_status"] for e in sc["edges"]} == {"scenario"} and len(sc["edges"]) == 5
    assert sc["evidence_legend"]["inferred"].startswith("Derived from data")
    energy = load_graph().to_dict(sector="water")
    assert all("water" in (load_graph().nodes[e["from_asset_id"]]["sector"],
                           load_graph().nodes[e["to_asset_id"]]["sector"]) for e in energy["edges"])


def test_multi_tier_path_through_scenario_assets():
    g = load_graph()
    tier1 = {f["asset_id"]: f for f in g.downstream("SUB_1", max_depth=1)}
    assert {"SCN_WTR_1", "SCN_TEL_1", "SCN_FIRE_1"} <= set(tier1)
    assert all(tier1[a]["weakest_evidence"] == "scenario" for a in ("SCN_WTR_1", "SCN_TEL_1", "SCN_FIRE_1"))
    assert g.downstream("SUB_1")                       # whole downstream set is finite
    # fire station is reachable two ways: directly from the substation, and via the telecom tower
    paths = sorted(p["path"] for p in g.simple_paths("SUB_1", "SCN_FIRE_1"))
    assert paths == [["SUB_1", "SCN_FIRE_1"], ["SUB_1", "SCN_TEL_1", "SCN_FIRE_1"]]
    # the hospital that depends on the water station is reachable directly (inferred) and via water (scenario)
    hosp = g.edge("S_WTR_HOSP")["to_asset_id"]
    by_len = {len(p["path"]): p["weakest_evidence"] for p in g.simple_paths("SUB_1", hosp)}
    assert by_len == {2: "inferred", 3: "scenario"}


def test_graph_agrees_with_the_existing_engine_except_for_duplicate_names():
    """The engine counts a hospital's supply links BY NAME; the graph links BY ID.
    They must agree, except where a name is shared by several hospitals."""
    from risk_engine.asset_context import get_asset_context
    g = load_graph(include_scenario=False)
    table = pd.read_csv(ROOT / "data" / "normalized" / "assets_normalized.csv")
    hospitals = table[table.asset_type == "Hospital"]
    dup_names = set(hospitals[hospitals.duplicated("name", keep=False)].name)
    mismatches = []
    for r in hospitals.itertuples():
        engine = get_asset_context(r.asset_id)["supply_links"]
        graph = len(g.in_edges(r.asset_id, evidence_status="inferred"))
        if (engine or 0) != graph:
            mismatches.append((r.asset_id, r.name, engine, graph))
    assert all(name in dup_names for _, name, _, _ in mismatches), mismatches
    print(f"  ({len(mismatches)} hospital(s) differ because their name is shared: {sorted({m[1] for m in mismatches})})")


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print("PASS", fn.__name__)
    print(f"\n{len(fns)} tests passed")
