"""
Step 6 acceptance tests: budget-constrained intervention selection. Offline; hand-calculated fixtures.
    python tests/test_intervention_optimizer.py
"""
import itertools
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import pandas as pd  # noqa: E402

from services import cascade_engine as ce  # noqa: E402
from services import intervention_optimizer as io  # noqa: E402
from services import service_survival_service as ss  # noqa: E402
from services.dependency_graph_service import build_graph, load_graph  # noqa: E402

POWER = "power_loss_after_backup"
W = {"energy": 0.2, "healthcare": 0.6, "water": 0.2}
FAIL = [{"asset_id": "S1", "at_hour": 0}]
STEPS = [0, 12]


def fixture_graph():
    nodes = {"S1": ("Substation", "energy", 4), "H1": ("Hospital", "healthcare", 5), "H2": ("Hospital", "healthcare", 5),
             "H3": ("Hospital", "healthcare", 5), "W1": ("Pumping Station", "water", 4)}
    a = pd.DataFrame([{"asset_id": i, "name": i, "asset_type": t, "sector": s, "criticality": c, "latitude": 1.0,
                       "longitude": 1.0, "data_quality": "ok", "source": "test"} for i, (t, s, c) in nodes.items()])
    e = pd.DataFrame([{"edge_id": f"e{n}", "from_asset_id": "S1", "to_asset_id": t, "dependency_type": "power_supply",
                       "direction": "from_to", "impact_rule": POWER, "evidence_status": "inferred", "source": "test",
                       "confidence": "low"} for n, t in enumerate(["H1", "H2", "H3", "W1"])])
    return build_graph(a, e)


def action(aid, types, cost, crews, lead, effect, **kw):
    return {"action_id": aid, "name": aid, "eligible_targets": {"asset_types": types, "asset_ids": kw.get("ids", [])},
            "cost": cost, "resource_requirements": {"crews": crews}, "lead_time_h": lead, "effect_model": effect,
            "evidence_basis": "assumed", "constraints": {"max_per_target": 1}}


CATALOG = [
    action("fuel_reserve", ["Hospital"], 2, 1, 2, {"type": "extend_backup", "hours": 12}),
    action("pump_top_up", ["Pumping Station"], 1, 1, 2, {"type": "extend_backup", "hours": 8}),
    action("slow_gen", ["Hospital", "Pumping Station"], 3, 1, 6, {"type": "protect_supply", "dependency_type": "power_supply"}),
    action("feeder", ["Substation"], 6, 1, 6, {"type": "protect_downstream", "dependency_type": "power_supply"}),
]


def opt(budget, **kw):
    args = dict(graph=fixture_graph(), initial_failures=FAIL, budget=budget, time_steps=STEPS, usci_weights=W,
                catalog=CATALOG, save=False, max_candidates=16)
    args.update(kw)
    return io.optimize(**args)


def ids(res):
    return sorted((a["action_id"], a["target"]) for a in res["selected_actions"])


def raises(fn):
    try:
        fn()
    except (io.OptimizerInputError, ss.ServiceModelError, ce.CascadeInputError):
        return
    raise AssertionError("expected an input error")


# ---------------------------------------------------------------- hand-calculated fixtures
def test_baseline_matches_hand_calculation():
    # USCI: t<4 -> 0.8 ; 4<=t<8 -> 0.64 ; t>=8 -> 0.16 ; mean over 12 h = (3.2 + 2.56 + 0.64) / 12
    r = opt(0)
    assert abs(r["baseline"]["objective_value"] - 6.4 / 12) < 1e-5
    assert r["selected_actions"] == [] and any("No action improves" in w for w in r["warnings"])
    assert r["intervention"]["objective_value"] == r["baseline"]["objective_value"]


def test_pump_top_up_gain_hand_calculated():
    r = opt(1)                                   # budget 1 affords only the 1-unit pump top-up
    assert ids(r) == [("pump_top_up", "W1")]
    assert abs(r["selected_actions"][0]["standalone_gain"] - 0.106667) < 1e-5        # 0.64 - 6.4/12
    assert abs(r["comparison"]["objective_delta"] - 0.106667) < 1e-5


def test_budget_3_picks_pump_plus_one_hospital():
    r = opt(3)                                   # pump (1) + one fuel reserve (2): 0.106667 + 0.053333 = 0.16
    assert [a for a, _ in ids(r)] == ["fuel_reserve", "pump_top_up"]
    assert abs(r["comparison"]["objective_delta"] - 0.16) < 1e-5 and r["budget_used"]["cost"] == 3.0


def test_budget_5_picks_pump_plus_two_hospitals():
    r = opt(5)                                   # 0.106667 + 2 * 0.053333 = 0.213333
    assert [a for a, _ in ids(r)].count("fuel_reserve") == 2 and ("pump_top_up", "W1") in ids(r)
    assert abs(r["comparison"]["objective_delta"] - 0.213333) < 1e-5


def test_tie_break_prefers_fewer_actions_at_equal_gain_and_cost():
    # budget 7: feeder (6) + pump (1) and pump + 3 fuel reserves (7) both give 0.266667 at cost 7
    r = opt(7)
    assert ids(r) == [("feeder", "S1"), ("pump_top_up", "W1")]
    assert abs(r["comparison"]["objective_delta"] - 0.266667) < 1e-5
    feeder = next(a for a in r["selected_actions"] if a["action_id"] == "feeder")
    assert sorted(feeder["assets_reached"]) == ["H1", "H2", "H3"] and feeder["assets_too_late_for"] == ["W1"]


def test_resource_limit_changes_the_choice():
    r = opt(5, resource_limits={"crews": 2})      # at most 2 crews: pump + one fuel reserve
    assert r["budget_used"]["resources_used"]["crews"] <= 2
    assert abs(r["comparison"]["objective_delta"] - 0.16) < 1e-5


def test_objective_min_usci_reports_no_gain_when_there_is_none():
    r = opt(1, objective="min_usci")              # pump fails exactly at 12 h, so the minimum does not rise
    assert r["selected_actions"] == []


# ---------------------------------------------------------------- eligibility and lead time
def test_lead_time_and_eligibility_reasons():
    r = opt(10)
    reasons = {(x["action_id"], x["target"]): x["reason"] for x in r["rejected_actions"]}
    assert reasons[("slow_gen", "W1")].startswith("ineligible: lead time 6 h")     # pump fails at 4 h, action lands at 6 h
    # a hospital only fails at 8 h, so the same 6 h action is on time there: never rejected for lead time
    assert not reasons.get(("slow_gen", "H1"), "").startswith("ineligible")
    # protect_downstream acts on what the substation SUPPLIES, so it is allowed on the failed substation itself
    assert "initial failure" not in reasons.get(("feeder", "S1"), "")
    assert ("feeder", "S1") in ids(r) or ("feeder", "S1") in reasons


def test_initial_failure_cannot_be_a_target_of_a_direct_action():
    cat = CATALOG + [action("fix_sub", ["Substation"], 1, 1, 0, {"type": "extend_backup", "hours": 5})]
    r = opt(10, catalog=cat)
    assert any(x["action_id"] == "fix_sub" and "initial failure" in x["reason"] for x in r["rejected_actions"])


def test_unaffected_assets_are_counted_not_considered():
    r = opt(5, initial_failures=[{"asset_id": "H1", "at_hour": 0}])     # failing a leaf affects nobody else
    assert r["selected_actions"] == [] and r["method"]["targets_not_affected_in_baseline_not_considered"] > 0


# ---------------------------------------------------------------- the search really is exhaustive
def test_matches_independent_brute_force():
    g = fixture_graph()
    cands = [("fuel_reserve", t, 2.0, 1.0, "extend", 12.0) for t in ("H1", "H2", "H3")] + \
            [("pump_top_up", "W1", 1.0, 1.0, "extend", 8.0)] + \
            [("slow_gen", t, 3.0, 1.0, "protect", None) for t in ("H1", "H2", "H3")]   # W1 too late (lead 6 > 4)

    def objective(subset):
        by_asset = {}
        protected = []
        for _, tgt, _, _, kind, hrs in subset:
            if kind == "extend":
                by_asset[tgt] = by_asset.get(tgt, 8.0 if tgt != "W1" else 4.0) + hrs
            else:
                protected.append((tgt, "power_supply"))
        c = ce.run_cascade(g, FAIL, STEPS, None, by_asset or None, protected)
        curve = ss.compute_service_survival(g, c, 0.5, None, W)["usci"]["curve"]
        return io._objective_value(curve, 12.0, "mean_usci")

    for budget in (2, 3, 4, 5, 7, 9):
        best = (-1, None)
        for n in range(len(cands) + 1):
            for sub in itertools.combinations(cands, n):
                if sum(c[2] for c in sub) > budget or len({c[1] for c in sub}) < len(sub):
                    continue
                v = objective(sub)
                if v > best[0] + 1e-9:
                    best = (v, sub)
        r = opt(budget, catalog=[c for c in CATALOG if c["action_id"] != "feeder"])
        assert abs(r["intervention"]["objective_value"] - best[0]) < 1e-5, (budget, r["intervention"]["objective_value"], best[0])


# ---------------------------------------------------------------- constraints and properties
def test_never_exceeds_budget_or_resources_and_more_budget_never_hurts():
    last = -1.0
    for budget in (0, 1, 2, 3, 4, 5, 6, 7, 8, 10, 15):
        for crews in (None, 1, 2, 3):
            r = opt(budget, resource_limits={"crews": crews} if crews else None)
            assert r["budget_used"]["cost"] <= budget + 1e-9
            if crews:
                assert r["budget_used"]["resources_used"].get("crews", 0) <= crews + 1e-9
            tg = [a["target"] for a in r["selected_actions"]]
            assert len(tg) == len(set(tg))                                   # one action per target
        v = opt(budget)["intervention"]["objective_value"]
        assert v >= last - 1e-9
        last = v


def test_baseline_and_intervention_use_identical_inputs_apart_from_actions():
    r = opt(7)
    assert r["comparison"]["same_scenario_and_rules"] is True
    plain = ss.run_full(fixture_graph(), FAIL, STEPS, usci_weights=W, save=False)
    assert r["baseline"]["usci"]["curve"] == plain["service_survival"]["usci"]["curve"]    # baseline = a plain run


def test_selected_actions_explain_themselves():
    r = opt(7)
    for a in r["selected_actions"]:
        assert {"cost", "resources", "lead_time_h", "evidence_basis", "marginal_gain_in_chosen_set",
                "standalone_gain", "assets_reached"} <= set(a)
        assert a["evidence_basis"] == "assumed" and a["marginal_gain_in_chosen_set"] > 0
    assert r["method"]["optimal_within"] == "all useful candidates" and not r["method"]["screened_by_heuristic"]
    assert "Decision support only" in r["human_review"]
    assert "probab" not in json.dumps(r).lower()


def test_screening_is_disclosed_when_candidates_are_cut():
    r = opt(5, max_candidates=2)
    assert r["method"]["screened_by_heuristic"] and r["method"]["optimal_within"] == "kept candidates"
    assert r["method"]["candidates_kept"] == 2 and any("screened" in w for w in r["warnings"])
    assert r["rejected_counts"].get("screened out", 0) >= 1


def test_tied_alternatives_are_reported():
    r = opt(3)
    fuel = next(a for a in r["selected_actions"] if a["action_id"] == "fuel_reserve")
    assert fuel["tied_alternatives"] == 2                                    # the other two identical hospitals


# ---------------------------------------------------------------- reproducibility
def test_deterministic_and_run_id_depends_on_inputs():
    a, b = opt(5), opt(5)
    assert a == b and a["run_id"].startswith("opt_") and a["run_id"] == b["run_id"]
    assert opt(6)["run_id"] != a["run_id"] and opt(5, objective="final_usci")["run_id"] != a["run_id"]


def test_result_is_saved_and_reloaded():
    with tempfile.TemporaryDirectory() as tmp:
        r = opt(5, save=True, runs_dir=tmp)
        assert ce.load_run(r["run_id"], runs_dir=tmp) == json.loads(json.dumps(r, default=str))


# ---------------------------------------------------------------- bad input
def test_bad_input_is_refused():
    for bad in ({"budget": -1}, {"objective": "profit"}, {"max_candidates": 0}, {"max_candidates": 17},
                {"resource_limits": {"crews": -2}}, {"catalog": []}, {"catalog": [{"action_id": "x"}]},
                {"catalog": [dict(CATALOG[0], effect_model={"type": "magic"})]},
                {"catalog": [CATALOG[0], CATALOG[0]]},
                {"catalog": [dict(CATALOG[0], cost=-1)]},
                {"initial_failures": []}, {"usci_weights": {"healthcare": 1.0}}):
        raises(lambda bad=bad: opt(**{"budget": 5, **bad}))


# ---------------------------------------------------------------- v2: materiality threshold and trimmed listing
def test_min_gain_drops_immaterial_actions_and_leaves_budget_unspent():
    r = opt(5, min_gain=0.06)                    # fuel reserves gain 0.053333 each, the pump 0.106667
    assert ids(r) == [("pump_top_up", "W1")] and r["budget_used"]["remaining"] == 4.0
    assert any(x["reason"].startswith("below materiality threshold") and x["action_id"] == "fuel_reserve"
               for x in r["rejected_actions"])
    assert r["method"]["min_gain"] == 0.06


def test_min_gain_zero_matches_the_unthresholded_result():
    a, b = opt(5, min_gain=0), opt(5)            # default threshold 0.001 is below every fixture gain
    assert ids(a) == ids(b) and a["comparison"]["objective_delta"] == b["comparison"]["objective_delta"]


def test_min_gain_is_part_of_the_run_id_and_is_validated():
    assert opt(5, min_gain=0)["run_id"] != opt(5, min_gain=0.06)["run_id"]
    raises(lambda: opt(5, min_gain=-1))
    raises(lambda: opt(5, min_gain=float("nan")))


def test_real_data_immaterial_hospital_picks_are_dropped_by_default():
    g, f = load_graph(), [{"asset_id": "SUB_1", "at_hour": 0}]
    kw = dict(budget=14, resource_limits={"crews": 5}, save=False,
              usci_weights={"healthcare": 0.4, "energy": 0.3, "water": 0.1, "telecom": 0.1, "public_safety": 0.1})
    r, r0 = io.optimize(g, f, **kw), io.optimize(g, f, min_gain=0, **kw)
    assert sorted(a["target"] for a in r["selected_actions"]) == ["SCN_TEL_1", "SCN_WTR_1"]
    assert r["budget_used"]["cost"] == 3.0 and r["budget_used"]["remaining"] == 11.0
    assert any(a["action_id"] == "fuel_reserve" for a in r0["selected_actions"])
    assert r["comparison"]["objective_delta"] > 0.99 * r0["comparison"]["objective_delta"]


def test_rejected_listing_is_trimmed_but_counts_are_complete():
    g, f = load_graph(), [{"asset_id": "SUB_1", "at_hour": 0}]
    kw = dict(budget=14, resource_limits={"crews": 5}, save=False)
    r = io.optimize(g, f, **kw)
    per = {}
    for x in r["rejected_actions"]:
        per[x["reason"].split(":")[0]] = per.get(x["reason"].split(":")[0], 0) + 1
    assert max(per.values()) <= io.REJECTED_PER_REASON
    assert sum(r["rejected_counts"].values()) == r["rejected_listing"]["total"] > len(r["rejected_actions"])
    full = io.optimize(g, f, include_all_rejected=True, **kw)
    assert len(full["rejected_actions"]) == full["rejected_listing"]["total"] == sum(full["rejected_counts"].values())
    assert full["comparison"]["objective_delta"] == r["comparison"]["objective_delta"]


# ---------------------------------------------------------------- real data
def test_real_data_budget_is_respected_and_improves_usci():
    g = load_graph()
    w = {"healthcare": 0.6, "energy": 0.2, "water": 0.1, "telecom": 0.05, "public_safety": 0.05}
    r = io.optimize(g, [{"asset_id": "SUB_1", "at_hour": 0}], budget=14, resource_limits={"crews": 5},
                    usci_weights=w, save=False)
    assert r["budget_used"]["cost"] <= 14 and r["budget_used"]["resources_used"].get("crews", 0) <= 5
    assert r["comparison"]["objective_delta"] > 0 and r["comparison"]["same_scenario_and_rules"]
    feeder = [a for a in r["selected_actions"] if a["action_id"] == "feeder_restoration"]
    assert feeder and feeder[0]["target"] == "SUB_1" and len(feeder[0]["assets_reached"]) > 100
    assert feeder[0]["assets_too_late_for"], "water/telecom feeds fail at 4 h, before the 6 h lead time"
    for s, v in r["comparison"]["per_service"].items():
        assert v["minimum_availability"]["delta"] >= -1e-9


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
