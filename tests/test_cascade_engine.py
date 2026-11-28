"""
Step 4 acceptance tests: time-stepped cascade engine. Offline; hand-calculated fixtures.
    python tests/test_cascade_engine.py
"""
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import pandas as pd  # noqa: E402

from services import cascade_engine as ce  # noqa: E402
from services.dependency_graph_service import build_graph, load_graph  # noqa: E402

POWER, DEGRADE = "power_loss_after_backup", "supply_loss_degrades_service"


def make(nodes, links):
    """nodes: {id: asset_type}; links: [(from, to, rule, evidence)]"""
    a = pd.DataFrame([{"asset_id": i, "name": i, "asset_type": t, "sector": "s", "latitude": 1.0,
                       "longitude": 1.0, "data_quality": "ok", "source": "test"} for i, t in nodes.items()])
    e = pd.DataFrame([{"edge_id": f"e{n}", "from_asset_id": f, "to_asset_id": t,
                       "dependency_type": "power_supply" if r == POWER else "service_supply",
                       "direction": "from_to", "impact_rule": r, "evidence_status": ev, "source": "test",
                       "confidence": "low"} for n, (f, t, r, ev) in enumerate(links)])
    return build_graph(a, e)


def run(graph, failures, **kw):
    return ce.run_cascade(graph, [{"asset_id": a, "at_hour": h} for a, h in failures], **kw)


def by_id(result):
    return {a["asset_id"]: a for a in result["affected_assets"]}


def raises(fn):
    try:
        fn()
    except ce.CascadeInputError:
        return
    raise AssertionError("expected CascadeInputError")


# ---------------------------------------------------------------- hand-calculated fixtures
def test_two_tier_chain_matches_hand_calculation():
    # A fails at 0 -> B (hospital, 8h backup by default override to 4) -> C degraded at once
    g = make({"A": "Substation", "B": "Hospital", "C": "Fire Station"},
             [("A", "B", POWER, "inferred"), ("B", "C", DEGRADE, "scenario")])
    r = by_id(run(g, [("A", 0)], backup_hours_by_asset={"B": 4}))
    assert r["B"]["failed_at_h"] == 4.0 and r["B"]["degraded_at_h"] == 4.0
    assert r["B"]["availability_by_step"] == {"0": 1.0, "2": 1.0, "4": 0.2, "8": 0.2, "12": 0.2}
    assert r["C"]["failed_at_h"] is None and r["C"]["degraded_at_h"] == 4.0   # B failed at 4, delay 0
    assert r["C"]["availability_by_step"]["4"] == 0.6 and r["C"]["survives_horizon"] is True
    assert (r["A"]["tier"], r["B"]["tier"], r["C"]["tier"]) == (0, 1, 2)


def test_backup_delays_add_up_across_tiers():
    g = make({"A": "Substation", "B": "X", "C": "X"}, [("A", "B", POWER, "inferred"), ("B", "C", POWER, "inferred")])
    r = by_id(run(g, [("A", 1)], backup_hours_by_asset={"B": 2, "C": 3}))
    assert r["B"]["failed_at_h"] == 3.0          # 1 + 2
    assert r["C"]["failed_at_h"] == 6.0          # B failed at 3, + 3


def test_redundant_suppliers_all_must_fail():
    g = make({"S1": "Substation", "S2": "Substation", "H": "Hospital"},
             [("S1", "H", POWER, "inferred"), ("S2", "H", POWER, "inferred")])
    only_one = run(g, [("S1", 0)])
    assert "H" not in by_id(only_one)                              # S2 keeps H supplied
    both = by_id(run(g, [("S1", 0), ("S2", 3)]))
    assert both["H"]["failed_at_h"] == 11.0                        # supply lost at 3 + 8h hospital backup
    assert both["H"]["causes"][0]["supply_lost_at_h"] == 3.0 and both["H"]["causes"][0]["delay_h"] == 8.0


def test_failure_beyond_horizon_is_reported_as_surviving():
    g = make({"A": "Substation", "H": "Hospital"}, [("A", "H", POWER, "inferred")])
    r = by_id(run(g, [("A", 6)]))                                   # 6 + 8 = 14 > 12 h horizon
    assert "H" not in r                                             # nothing happens to H within 12 h
    r2 = by_id(run(g, [("A", 6)], time_steps=[0, 6, 14]))
    assert r2["H"]["failed_at_h"] == 14.0 and r2["H"]["availability_by_step"]["14"] == 0.2


def test_cycles_terminate():
    g = make({"X": "Substation", "Y": "Substation"}, [("X", "Y", POWER, "inferred"), ("Y", "X", POWER, "inferred")])
    r = by_id(run(g, [("X", 0)]))
    assert r["X"]["failed_at_h"] == 0.0 and r["Y"]["failed_at_h"] == 0.0     # unknown type -> no backup


def test_no_failures_means_no_effect_beyond_the_failed_asset():
    g = make({"A": "Substation", "B": "Hospital"}, [("A", "B", POWER, "inferred")])
    assert set(by_id(run(g, [("B", 0)]))) == {"B"}                  # failing a leaf affects nothing else


def test_causal_paths_are_returned():
    g = make({"A": "Substation", "B": "Hospital", "C": "Fire Station"},
             [("A", "B", POWER, "inferred"), ("B", "C", DEGRADE, "scenario")])
    r = by_id(run(g, [("A", 0)], backup_hours_by_asset={"B": 4}))
    assert r["C"]["causal_paths"] == [{"path": ["A", "B", "C"], "edge_ids": ["e0", "e1"],
                                       "weakest_evidence": "scenario"}]
    assert r["A"]["causal_paths"] == []                                   # the initial failure has no cause


def test_real_data_returns_every_causal_route_to_the_scenario_hospital():
    r = by_id(run(load_graph(), [("SUB_1", 0)]))
    routes = [p["path"] for p in r["HOS_1157"]["causal_paths"]]
    assert ["SUB_1", "HOS_1157"] in routes and ["SUB_1", "SCN_WTR_1", "HOS_1157"] in routes


# ---------------------------------------------------------------- properties
def test_availability_never_recovers_and_stays_in_range():
    g = load_graph()
    for res_a in run(g, [("SUB_1", 0)])["affected_assets"]:
        vals = list(res_a["availability_by_step"].values())
        assert all(0.0 <= v <= 1.0 for v in vals) and vals == sorted(vals, reverse=True)


def test_deterministic_and_run_id_depends_on_inputs_only():
    g = load_graph()
    a = ce.run_and_record(g, [{"asset_id": "SUB_1", "at_hour": 0}], save=False)
    b = ce.run_and_record(g, [{"asset_id": "SUB_1", "at_hour": 0}], save=False)
    c = ce.run_and_record(g, [{"asset_id": "SUB_1", "at_hour": 2}], save=False)
    assert a == b and a["run_id"] == b["run_id"] and a["run_id"] != c["run_id"]
    d = ce.run_and_record(g, [{"asset_id": "SUB_1", "at_hour": 0}], backup_hours_by_type={"Hospital": 6}, save=False)
    assert d["run_id"] != a["run_id"]                              # an assumption change is a different run


def test_run_is_saved_and_reloaded_identically():
    g = load_graph()
    with tempfile.TemporaryDirectory() as tmp:
        r = ce.run_and_record(g, [{"asset_id": "SUB_1", "at_hour": 0}], runs_dir=tmp)
        assert ce.load_run(r["run_id"], runs_dir=tmp) == json.loads(json.dumps(r, default=str))
        try:
            ce.load_run("../x", runs_dir=tmp)
        except FileNotFoundError:
            pass
        else:
            raise AssertionError("path-like run id must be refused")


def test_baseline_and_intervention_differ_only_by_the_input_you_change():
    g = load_graph()
    base = ce.run_cascade(g, [{"asset_id": "SUB_1", "at_hour": 0}])
    longer = ce.run_cascade(g, [{"asset_id": "SUB_1", "at_hour": 0}], backup_hours_by_type={"Hospital": 12})
    assert base["inputs"]["graph_fingerprint"] == longer["inputs"]["graph_fingerprint"]
    assert base["summary"]["assets_failed_within_horizon"] >= longer["summary"]["assets_failed_within_horizon"]
    h_base = by_id(base)["HOS_2"]["failed_at_h"]
    h_long = by_id(longer)["HOS_2"]["failed_at_h"]
    assert h_long > h_base                                          # more backup never makes it fail sooner


# ---------------------------------------------------------------- real data, independent recomputation
def test_real_data_matches_independent_calculation():
    g = load_graph()
    res = by_id(run(g, [("SUB_1", 0)]))
    edges = pd.read_csv(ROOT / "data" / "normalized" / "dependency_edges.csv")
    power = edges[edges["impact_rule"] == POWER]
    suppliers = power.groupby("to_asset_id")["from_asset_id"].apply(set)
    only_sub1 = {h for h, s in suppliers.items() if s == {"SUB_1"}}
    shared = {h for h, s in suppliers.items() if "SUB_1" in s and s != {"SUB_1"}}
    assert only_sub1, "fixture expectation: some hospitals depend only on SUB_1"
    for h in only_sub1:
        assert res[h]["failed_at_h"] == 8.0, h                      # hospital backup 8 h (assumed)
        assert res[h]["chain_evidence"] == "inferred"
    for h in shared:
        assert h not in res or res[h]["failed_at_h"] is None, h     # another substation keeps them supplied


def test_scenario_chain_is_labelled_scenario_and_degrades_the_hospital():
    g = load_graph()
    res = by_id(run(g, [("SUB_1", 0)]))
    assert res["SCN_WTR_1"]["is_scenario"] and res["SCN_WTR_1"]["failed_at_h"] == 4.0     # pump 4 h backup
    assert res["SCN_WTR_1"]["chain_evidence"] == "scenario"
    hos = res["HOS_1157"]                                            # depends on the scenario water supply
    assert hos["degraded_at_h"] <= 4.0 and hos["availability_by_step"]["4"] <= 0.6
    assert any(c["impact_rule"] == DEGRADE and c["link_evidence"] == "scenario" for c in hos["causes"])


def test_assumptions_are_declared_in_the_output():
    out = run(load_graph(), [("SUB_1", 0)])
    assert out["model_rules"]["provenance"] == "assumed" and out["model_rules"]["restoration"] == "not modelled"
    assert out["inputs"]["initial_failures"][0]["basis"].startswith("assumed scenario failure")
    assert out["summary"]["uses_inferred_links"] is True and "not a prediction" in out["kind"]
    assert "probab" not in json.dumps(out).replace("not a prediction and not a probability", "").lower()


# ---------------------------------------------------------------- bad input is refused
def test_bad_input_is_refused():
    g = load_graph()
    raises(lambda: run(g, []))
    raises(lambda: run(g, [("NOPE", 0)]))
    raises(lambda: run(g, [("SUB_1", -1)]))
    raises(lambda: run(g, [("SUB_1", 0)], time_steps=[]))
    raises(lambda: run(g, [("SUB_1", 0)], backup_hours_by_type={"Hospital": -3}))
    raises(lambda: run(g, [("SUB_1", 0)], backup_hours_by_asset={"NOPE": 3}))
    bad = make({"A": "X", "B": "X"}, [("A", "B", "magic_rule", "inferred")])
    raises(lambda: run(bad, [("A", 0)]))


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print("PASS", name)
        except Exception as exc:
            failed += 1
            print("FAIL", name, "->", repr(exc))
    print(f"\n{len(tests) - failed} tests passed" if not failed else f"\n{failed} FAILED")
    sys.exit(1 if failed else 0)
