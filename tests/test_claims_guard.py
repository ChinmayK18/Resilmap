"""
Step 8 tests: claims guard (blueprint section 12). Offline.
    python tests/test_claims_guard.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from services import claims_guard as cg  # noqa: E402


def rules(text):
    return {v["rule"] for v in cg.scan_text(text)}


# ---------------------------------------------------------------- banned wording is caught
def test_guarantee_is_caught():
    assert "guarantee" in rules("This plan guarantees the hospital stays powered.")


def test_accuracy_percentage_is_caught():
    r = rules("The model is 95% accurate.")
    assert "percent_confidence" in r and "accuracy_claim" in r


def test_probability_is_caught():
    assert "probability" in rules("Failure probability for SUB_1 is high.")


def test_prediction_is_caught():
    assert "prediction" in rules("ResilMap predicts which substations fail.")


def test_will_fail_or_survive_is_caught():
    assert "will_fail_or_survive" in rules("The hospital will survive for 12 hours.")
    assert "will_fail_or_survive" in rules("SUB_1 will fail at hour 4.")


def test_globally_optimal_and_novelty_are_caught():
    assert "globally_optimal" in rules("The portfolio is globally optimal.")
    assert "novelty" in rules("The world's first resilience twin.")
    assert "unique" in rules("A unique approach.")


def test_real_time_status_is_caught():
    assert "real_time_status" in rules("Shows real-time status of every Mumbai substation.")


# ---------------------------------------------------------------- disclaimers are allowed
def test_negated_disclaimers_pass():
    for ok in ["0-100 relative index (not a probability)",
               "Hypothetical outage (assumed, not predicted from hazard data)",
               "no confidence percentage is given because there is no statistical basis for one",
               "This does not guarantee any outcome.",
               "This is a modelled what-if comparison, not a forecast."]:
        assert cg.scan_text(ok) == [], ok


def test_negation_does_not_leak_across_sentences():
    assert "guarantee" in rules("This is not a forecast. We guarantee survival.")


# ---------------------------------------------------------------- structured outputs
def test_field_names_are_caught():
    found = cg.scan({"asset": "SUB_1", "failure_probability": 0.3})
    assert [v["rule"] for v in found] == ["probability_field"] and found[0]["where"] == "$.failure_probability"


def test_nested_lists_are_scanned_with_paths():
    found = cg.scan({"statements": [{"text": "fine"}, {"text": "It will collapse."}]})
    assert len(found) == 1 and found[0]["where"] == "$.statements[1].text"


def test_facility_names_are_data_not_claims():
    assert cg.scan({"name": "Unique Hospital", "target_name": "Guaranteed Care Clinic"}) == []


def test_assert_clean_raises_with_details():
    try:
        cg.assert_clean({"text": "95% accuracy"}, "demo")
    except AssertionError as exc:
        assert "demo" in str(exc) and "$.text" in str(exc)
        return
    raise AssertionError("expected AssertionError")


def test_briefing_banned_list_is_covered_by_the_guard():
    """Everything the Step 7 briefing validator bans must also be caught here."""
    samples = ["guaranteed", "95% accuracy", "accuracy", "globally optimal", "world's first", "first-ever",
               "unique", "will fail", "real-time status"]
    for s in samples:
        assert cg.scan_text(f"The system is {s}."), s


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
