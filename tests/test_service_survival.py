"""
Step 5 acceptance tests: service availability, survival time, USCI. Offline; hand-calculated fixtures.
    python tests/test_service_survival.py
"""
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import pandas as pd  # noqa: E402

from services import cascade_engine as ce  # noqa: E402
from services import service_survival_service as ss  # noqa: E402
from services.dependency_graph_service import build_graph, load_graph  # noqa: E402

POWER = "power_loss_after_backup"


def make(nodes, links):
    """nodes: {id: (asset_type, sector, criticality)}; links: [(from, to)] all power links."""
    a = pd.DataFrame([{"asset_id": i, "name": i, "asset_type": t, "sector": s, "criticality": c, "latitude": 1.0,
                       "longitude": 1.0, "data_quality": "ok", "source": "test"} for i, (t, s, c) in nodes.items()])
    e = pd.DataFrame([{"edge_id": f"e{n}", "from_asset_id": f, "to_asset_id": t, "dependency_type": "power_supply",
                       "direction": "from_to", "impact_rule": POWER, "evidence_status": "inferred", "source": "test",
                       "confidence": "low"} for n, (f, t) in enumerate(links)])
    return build_graph(a, e)


def fixture(c1=5, c2=5):
    # S1 (energy, crit 4) feeds H1 and H2 (healthcare). Backups: H1 4 h, H2 8 h. S1 fails at hour 0.
    return make({"S1": ("Substation", "energy", 4), "H1": ("Hospital", "healthcare", c1),
                 "H2": ("Hospital", "healthcare", c2)}, [("S1", "H1"), ("S1", "H2")])


def go(graph, **kw):
    base = dict(initial_failures=[{"asset_id": "S1", "at_hour": 0}], backup_hours_by_asset={"H1": 4, "H2": 8},
                save=False)
    base.update(kw)
    return ss.run_full(graph, **base)


def raises(fn):
    try:
        fn()
    except (ss.ServiceModelError, ce.CascadeInputError):
        return
    raise AssertionError("expected an input error")


def curve(res, sector):
    return {c["hour"]: c["availability"] for c in res["service_survival"]["services"][sector]["availability_curve"]}


# ---------------------------------------------------------------- hand-calculated fixtures
def test_service_availability_matches_hand_calculation():
    h = curve(go(fixture()), "healthcare")
    assert h[0.0] == 1.0 and h[2.0] == 1.0
    assert h[4.0] == 0.6          # (0.2*5 + 1*5) / 10
    assert h[8.0] == 0.2          # (0.2*5 + 0.2*5) / 10
    e = curve(go(fixture()), "energy")
    assert e[0.0] == 0.0 and e[12.0] == 0.0          # the failed substation is the whole energy service


def test_survival_time_is_the_exact_first_crossing():
    g = fixture()
    svc = lambda **kw: go(g, **kw)["service_survival"]["services"]["healthcare"]
    assert svc()["survival_time_h"] == 8.0                                   # 0.6 at t=4 is not < 0.5; 0.2 at t=8 is
    assert svc(default_threshold=0.7)["survival_time_h"] == 4.0              # 0.6 < 0.7 at t=4
    assert svc(service_thresholds={"healthcare": 0.7})["survival_time_h"] == 4.0
    assert go(g)["service_survival"]["services"]["energy"]["survival_time_h"] == 0.0   # already below at t=0


def test_no_crossing_is_reported_explicitly():
    h = go(fixture(), default_threshold=0.1)["service_survival"]["services"]["healthcare"]
    assert h["survival_time_h"] is None and h["survival_status"] == "threshold not crossed within horizon"
    assert h["minimum_availability"] == 0.2
    # the comparison is strict: availability exactly equal to theta is NOT a crossing
    b = go(fixture(), service_thresholds={"healthcare": 0.2})["service_survival"]["services"]["healthcare"]
    assert b["survival_time_h"] is None


def test_criticality_weighting_changes_the_service_curve():
    res = go(fixture(c1=3, c2=1))
    assert curve(res, "healthcare")[4.0] == 0.4                              # (0.2*3 + 1*1) / 4
    assert res["service_survival"]["services"]["healthcare"]["survival_time_h"] == 4.0   # 0.4 < 0.5 already at 4


def test_crossing_time_is_not_rounded_to_a_grid():
    g = make({"S1": ("Substation", "energy", 4), "H1": ("Hospital", "healthcare", 5)}, [("S1", "H1")])
    res = ss.run_full(g, [{"asset_id": "S1", "at_hour": 0}], backup_hours_by_asset={"H1": 2.5},
                      time_steps=[0, 6], save=False)
    assert res["service_survival"]["services"]["healthcare"]["survival_time_h"] == 2.5


def test_usci_matches_hand_calculation():
    u = go(fixture())["service_survival"]["usci"]
    assert u["weights"] == {"energy": 0.5, "healthcare": 0.5} and u["weights_basis"].startswith("assumed")
    assert u["by_step"] == {"0": 0.5, "2": 0.5, "4": 0.3, "8": 0.1, "12": 0.1}
    # per-service values always sit next to the aggregate
    last = u["curve"][-1]
    assert last["per_service"] == {"energy": 0.0, "healthcare": 0.2} and u["minimum"] == 0.1
    w = go(fixture(), usci_weights={"healthcare": 0.8, "energy": 0.2})["service_survival"]["usci"]
    assert w["by_step"]["8"] == 0.16 and w["weights_basis"] == "assumed: supplied by the user"


def test_sensitivity_low_base_high_hand_calculated():
    res = go(fixture(), default_threshold=0.7, with_sensitivity=True)
    c = res["sensitivity"]["cases"]
    assert c["low"]["survival_time_h"]["healthcare"] == 2.0                  # backups halved: H1 fails at 2
    assert c["base"]["survival_time_h"]["healthcare"] == 4.0
    assert c["high"]["survival_time_h"]["healthcare"] == 6.0                 # backups x1.5: H1 at 6
    assert "not a statistical confidence interval" in res["sensitivity"]["note"]
    assert c["low"]["usci_minimum"] <= c["base"]["usci_minimum"] <= c["high"]["usci_minimum"]


def test_unconnected_assets_are_not_counted_as_fine():
    g = make({"S1": ("Substation", "energy", 4), "H1": ("Hospital", "healthcare", 5),
              "Z": ("Hospital", "healthcare", 5), "W": ("Pumping Station", "water", 4)}, [("S1", "H1")])
    res = ss.run_full(g, [{"asset_id": "S1", "at_hour": 0}], backup_hours_by_asset={"H1": 4}, save=False)
    svc = res["service_survival"]
    assert svc["services"]["healthcare"]["n_assets_modelled"] == 1          # Z has no edges -> left out
    assert "water" not in svc["services"] and any("water" in w for w in svc["warnings"])


# ---------------------------------------------------------------- reproducibility
def test_run_id_covers_the_service_model_inputs():
    g = fixture()
    a, b = go(g), go(g)
    assert a == b and a["run_id"] == b["run_id"]
    assert go(g, default_threshold=0.7)["run_id"] != a["run_id"]
    assert go(g, usci_weights={"healthcare": 0.8, "energy": 0.2})["run_id"] != a["run_id"]
    assert go(g, with_sensitivity=True)["run_id"] != a["run_id"]


def test_full_run_is_saved_and_reloaded():
    g = fixture()
    with tempfile.TemporaryDirectory() as tmp:
        r = go(g, save=True, runs_dir=tmp)
        assert ce.load_run(r["run_id"], runs_dir=tmp) == json.loads(json.dumps(r, default=str))


# ---------------------------------------------------------------- bad parameters are refused
def test_bad_parameters_are_refused():
    g = fixture()
    for bad in ({"default_threshold": 0}, {"default_threshold": 1.2}, {"service_thresholds": {"nope": 0.5}},
                {"service_thresholds": {"healthcare": 2}},
                {"usci_weights": {"healthcare": 0.5, "energy": 0.4}},          # sums to 0.9
                {"usci_weights": {"healthcare": 1.0}},                          # misses a sector
                {"usci_weights": {"healthcare": 0.5, "energy": 0.5, "x": 0.0}},
                {"usci_weights": {"healthcare": 1.5, "energy": -0.5}}):
        raises(lambda bad=bad: go(g, **bad))


# ---------------------------------------------------------------- real data, independent recomputation
def test_real_data_healthcare_curve_matches_independent_calculation():
    g = load_graph()
    res = ss.run_full(g, [{"asset_id": "SUB_1", "at_hour": 0}], save=False)
    d = ROOT / "data" / "normalized"
    assets = pd.read_csv(d / "assets_normalized.csv").set_index("asset_id")
    edges = pd.concat([pd.read_csv(d / "dependency_edges.csv"), pd.read_csv(d / "scenario_edges.csv")])
    connected = set(edges["from_asset_id"]) | set(edges["to_asset_id"])
    scope = [h for h in connected if h in assets.index and assets.loc[h, "sector"] == "healthcare"]
    power = edges[edges["impact_rule"] == POWER].groupby("to_asset_id")["from_asset_id"].apply(set)
    only_sub1 = {h for h, sup in power.items() if sup == {"SUB_1"}}

    def expected(t):
        num = den = 0.0
        for h in scope:
            c = float(assets.loc[h, "criticality"])
            a = 1.0
            if t >= 8 and h in only_sub1:
                a = 0.2
            if t >= 4 and h == "HOS_1157":                                   # scenario water supply lost at 4 h
                a = min(a, 0.6)
            num, den = num + c * a, den + c
        return num / den

    got = curve(res, "healthcare")
    for t in (0.0, 4.0, 8.0, 12.0):
        assert abs(got[t] - expected(t)) < 1e-5, (t, got[t], expected(t))
    assert res["service_survival"]["services"]["healthcare"]["n_assets_modelled"] == len(scope)


def test_illustrative_services_are_flagged_in_real_run():
    res = ss.run_full(load_graph(), [{"asset_id": "SUB_1", "at_hour": 0}], save=False)
    sv = res["service_survival"]["services"]
    assert sv["water"]["is_scenario_only"] and sv["telecom"]["is_scenario_only"]
    assert not sv["healthcare"]["is_scenario_only"] and not sv["energy"]["is_scenario_only"]
    assert any("illustrative" in w for w in res["service_survival"]["warnings"])
    assert "probab" not in json.dumps(res["service_survival"]).lower()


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
