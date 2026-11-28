"""
Step 7 acceptance tests: evidence-grounded briefing. Offline; hand-calculated fixtures.
    python tests/test_briefing_service.py
Every numeric statement must map to the structured run output; assumptions and the human-approval reminder are present.
"""
import copy
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "tests"))

from services import briefing_service as bs  # noqa: E402
from services import cascade_engine as ce  # noqa: E402
from services import intervention_optimizer as io  # noqa: E402
from services.dependency_graph_service import load_graph  # noqa: E402
from test_intervention_optimizer import opt  # noqa: E402  (fixture graph + catalog)


def text_of(b):
    return "\n".join(s["text"] for s in b["statements"])


def raises(fn, exc=bs.BriefingInputError):
    try:
        fn()
    except exc:
        return
    raise AssertionError("expected an error")


# ---------------------------------------------------------------- hand-calculated fixture
def test_fixture_numbers_match_hand_calculation():
    # opt(1): pump top-up. baseline mean USCI 6.4/12 = 0.533, with the pump 0.64, gain 0.107 (see optimizer tests)
    b = bs.generate_briefing(opt(1))
    t = text_of(b)
    assert b["validation"]["ok"], b["validation"]["errors"]
    assert "0.533" in t and "0.640" in t and "0.107" in t
    assert "pump_top_up at W1" in t and "cost 1, resources: crews 1" in t
    assert "Budget used: 1 of 1 cost units (0 unspent)" in t


def test_no_action_run_is_briefed_honestly():
    b = bs.generate_briefing(opt(0))
    t = text_of(b)
    assert b["validation"]["ok"]
    assert "No action improves the objective" in t and "recommended portfolio" not in t


# ---------------------------------------------------------------- grounding
def test_every_number_is_backed_and_evidence_matches_the_run():
    run = opt(5)
    b = bs.generate_briefing(run)
    v = b["validation"]
    assert v["ok"] and v["numeric_tokens_checked"] > 20 and v["evidence_checked"] == len(b["evidence"])
    for e in b["evidence"]:                         # each evidence entry is re-readable from the run
        assert bs._render(bs._resolve(run, e["path"]), e["fmt"], e["none_text"]) == e["rendered"]


def test_a_tampered_number_is_caught():
    run = opt(5)
    b = bs.generate_briefing(run)
    st = next(s for s in b["statements"] if s["section"] == "Headline")
    st["text"] = st["text"].replace("0.", "9.", 1)
    v = bs.validate_briefing(b, run)
    assert not v["ok"] and any("not backed" in e for e in v["errors"])


def test_an_invented_number_is_caught():
    run = opt(5)
    b = bs.generate_briefing(run)
    b["statements"][0]["text"] += " Expect 42 hospitals to be saved."
    assert not bs.validate_briefing(b, run)["ok"]


def test_stale_evidence_against_a_changed_run_is_caught():
    run = opt(5)
    b = bs.generate_briefing(run)
    changed = copy.deepcopy(run)
    changed["comparison"]["objective_delta"] += 0.01
    assert not bs.validate_briefing(b, changed)["ok"]


def test_unknown_evidence_id_and_altered_verbatim_text_are_caught():
    run = opt(5)
    b = bs.generate_briefing(run)
    b["statements"][0]["evidence"].append("E9999")
    assert not bs.validate_briefing(b, run)["ok"]
    b = bs.generate_briefing(run)
    st = next(s for s in b["statements"] if s.get("verbatim_of") == "human_review")
    st["text"] = "Fully automatic."
    v = bs.validate_briefing(b, run)
    assert not v["ok"] and any("not identical" in e for e in v["errors"])


def test_banned_claims_are_caught():
    run = opt(5)
    b = bs.generate_briefing(run)
    b["statements"][1]["text"] += " Survival is guaranteed with 95% accuracy."
    errs = bs.validate_briefing(b, run)["errors"]
    assert any("banned" in e for e in errs)


# ---------------------------------------------------------------- required content
def test_assumptions_uncertainty_and_human_approval_are_present():
    run = opt(5)
    b = bs.generate_briefing(run)
    titles = [s["title"] for s in b["sections"]]
    for needed in ("Assumptions and evidence", "Uncertainty", "Human approval"):
        assert needed in titles
    t = text_of(b)
    assert run["human_review"] in t and "assumed placeholders" in t
    assert "not a forecast" in t and "no confidence percentage" in t
    assert run["human_review"] in b["markdown"]
    assert all(w in t for w in run["warnings"]), "every run warning is carried through verbatim"


def test_text_never_uses_probability_or_accuracy_claims():
    t = text_of(bs.generate_briefing(opt(5))).lower()
    for bad in ("probabilit", "accuracy", "guarantee", "globally optimal"):
        assert bad not in t


# ---------------------------------------------------------------- rewriter hook
def test_rewriter_cannot_inject_numbers_or_claims():
    run = opt(5)
    b = bs.generate_briefing(run, rewriter=lambda x: x + " Exactly 77 people are safe, guaranteed.")
    assert b["validation"]["ok"] and "77" not in text_of(b)
    assert b["rewriter_reverted"], "bad rewrites are reverted to the template text"


def test_rewriter_may_change_wording_when_numbers_are_kept():
    run = opt(5)
    b = bs.generate_briefing(run, rewriter=lambda x: x.replace("Without action", "If nothing is done"))
    assert b["validation"]["ok"] and "If nothing is done" in text_of(b)


def test_broken_rewriter_falls_back_to_template():
    def boom(_):
        raise RuntimeError("model offline")
    b = bs.generate_briefing(opt(5), rewriter=boom)
    assert b["validation"]["ok"] and "Without action" in text_of(b)


# ---------------------------------------------------------------- determinism, input handling
def test_deterministic_and_id_follows_the_run():
    a, b = bs.generate_briefing(opt(5)), bs.generate_briefing(opt(5))
    assert a["markdown"] == b["markdown"] and a["briefing_id"] == b["briefing_id"]
    assert bs.generate_briefing(opt(3))["briefing_id"] != a["briefing_id"]


def test_non_optimizer_input_is_refused():
    raises(lambda: bs.generate_briefing({"run_id": "run_x", "summary": {}}))
    raises(lambda: bs.generate_briefing("opt_1"))


def test_saved_run_round_trip_gives_identical_briefing():
    with tempfile.TemporaryDirectory() as d:
        run = opt(5, save=True, runs_dir=d)
        loaded = ce.load_run(run["run_id"], d)
        assert bs.generate_briefing(loaded)["markdown"] == bs.generate_briefing(run)["markdown"]


# ---------------------------------------------------------------- real data
def test_real_data_briefing_flags_illustrative_gain_and_delay():
    g = load_graph()
    run = io.optimize(g, [{"asset_id": "SUB_1", "at_hour": 0}], 14, {"crews": 5}, save=False,
                      usci_weights={"healthcare": 0.4, "energy": 0.3, "water": 0.1, "telecom": 0.1,
                                    "public_safety": 0.1})
    b = bs.generate_briefing(run)
    t = text_of(b)
    assert b["validation"]["ok"], b["validation"]["errors"]
    assert "illustrative scenario assets" in t and "delay the threshold crossing but do not prevent" in t
    assert "119 assets are affected" in t and "first cascade failure comes at hour 4" in t
    share = bs._derived_scenario_share(run)
    assert abs(share - 100.0) < 1e-6 and "About 100%" in t        # both funded actions are scenario assets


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
