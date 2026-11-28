"""
Step 8 end-to-end test, fully OFFLINE (all network calls are blocked):
    hazard outage -> labelled fallback fixture -> explainable risk -> cascade + survival
    -> budget-constrained optimizer -> saved run -> evidence-grounded briefing -> claims scan

    python tests/test_end_to_end.py

Uses the real data in data/normalized/ (run scripts/normalize_data.py first).
The hazard fixture used here is a temporary SAMPLE written by the test, so the result does not depend on
whatever snapshot is in data/fixtures/. A separate test checks that the repo fixture itself loads.
"""
import json
import ipaddress
import socket
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from services import briefing_service as bs  # noqa: E402
from services import cascade_engine as ce  # noqa: E402
from services import claims_guard as cg  # noqa: E402
from services import hazard_ingestion as hi  # noqa: E402
from services import intervention_optimizer as io  # noqa: E402
from services import risk_explanation_service as rx  # noqa: E402
from services import service_survival_service as ss  # noqa: E402
from services.dependency_graph_service import load_graph  # noqa: E402

# The 12-hour Mumbai crisis used in the demo (same body as the Step 6/7 Swagger runs).
FAILURES = [{"asset_id": "SUB_1", "at_hour": 0}]
BUDGET = 14
LIMITS = {"crews": 5}
WEIGHTS = {"healthcare": 0.4, "energy": 0.3, "water": 0.1, "telecom": 0.1, "public_safety": 0.1}

SAMPLE_FIXTURE = {
    "provider": "Sample fixture", "data_kind": "sample", "observed_at": None, "valid_from": None, "valid_to": None,
    "temperature_c": 33.0, "humidity_percent": 85, "precipitation_mm": 24.8, "wind_speed_kmh": 22,
    "weather_code": None, "precipitation_basis": "hand-written sample value", "fixture_origin": "hand_written_sample",
}


# ---------------------------------------------------------------- network blocker
class NetworkBlocked(OSError):
    pass


class _Block:
    """Block outbound sockets/DNS while permitting Windows' internal loopback socketpair."""

    def __init__(self):
        self.attempts = []

    def _deny(self, what):
        def f(*a, **k):
            # Python's Windows Proactor event loop builds socketpair with a local TCP
            # connection. Starlette TestClient uses that loopback pair for its in-process
            # ASGI portal; it is not an outbound API request.
            if what in ("connect", "connect_ex") and len(a) > 1:
                address = a[1]
                if isinstance(address, tuple) and address:
                    try:
                        if ipaddress.ip_address(address[0]).is_loopback:
                            original = self._saved[0 if what == "connect" else 1]
                            return original(*a, **k)
                    except ValueError:
                        pass
            self.attempts.append(what)
            raise NetworkBlocked(f"network blocked by test ({what})")
        return f

    def __enter__(self):
        self._saved = (socket.socket.connect, socket.socket.connect_ex, socket.create_connection, socket.getaddrinfo)
        socket.socket.connect = self._deny("connect")
        socket.socket.connect_ex = self._deny("connect_ex")
        socket.create_connection = self._deny("create_connection")
        socket.getaddrinfo = self._deny("getaddrinfo")
        return self

    def __exit__(self, *exc):
        socket.socket.connect, socket.socket.connect_ex, socket.create_connection, socket.getaddrinfo = self._saved
        return False


def _fixture_file(tmp):
    p = Path(tmp) / "hazards_fallback.json"
    p.write_text(json.dumps(SAMPLE_FIXTURE), encoding="utf-8")
    return p


def run_pipeline(tmp):
    """Run every stage offline. Returns a dict of stage outputs + network attempts per stage."""
    out, net = {}, {}
    with _Block() as block:
        # 1. hazard: the REAL provider fetchers are used; the network block makes them fail -> fallback fixture
        svc = hi.HazardService(fixture_path=_fixture_file(tmp))
        out["hazard"] = svc.get_current()
        net["hazard"] = len(block.attempts)

        before = len(block.attempts)
        graph = load_graph(include_scenario=True)
        out["explain"] = rx.explain_asset_risk("SUB_1", rx.hazards_from_snapshot(out["hazard"]))
        out["survival"] = ss.run_full(graph, FAILURES, usci_weights=WEIGHTS, save=False)
        out["optimizer"] = io.optimize(graph, FAILURES, BUDGET, LIMITS, usci_weights=WEIGHTS,
                                       save=True, runs_dir=tmp)
        out["saved_run"] = ce.load_run(out["optimizer"]["run_id"], tmp)
        out["briefing"] = bs.generate_briefing(out["saved_run"])
        net["downstream"] = len(block.attempts) - before
    return out, net


_CACHE = {}


def pipeline():
    if "p" not in _CACHE:
        _CACHE["tmp"] = tempfile.mkdtemp()
        _CACHE["p"] = run_pipeline(_CACHE["tmp"])
    return _CACHE["p"]


def text_of(b):
    return "\n".join(s["text"] for s in b["statements"])


# ---------------------------------------------------------------- end-to-end
def test_hazard_outage_falls_back_to_labelled_fixture():
    out, net = pipeline()
    r = out["hazard"]["retrieval"]
    assert r["status"] == "fallback_fixture" and r["is_fallback"] is True
    assert r["data_kind"] == "sample" and "SAMPLE FALLBACK" in r["banner"]
    assert [a["ok"] for a in r["attempts"]] == [False, False]            # both live providers tried and failed
    assert all("network blocked" in a["error"] for a in r["attempts"])
    assert net["hazard"] >= 2


def test_downstream_stages_make_no_network_calls():
    _, net = pipeline()
    assert net["downstream"] == 0, f"{net['downstream']} network attempt(s) after the hazard stage"


def test_fallback_label_is_carried_into_the_risk_explanation():
    out, _ = pipeline()
    ev = out["explain"]["hazards"][0]["components"]["hazard"]["evidence"]
    assert ev["is_fallback"] is True and ev["retrieval_status"] == "fallback_fixture" and ev["data_kind"] == "sample"


def test_cascade_and_survival_cover_every_service_over_12_hours():
    out, _ = pipeline()
    s = out["survival"]
    assert set(s["service_survival"]["services"]) == {"energy", "healthcare", "water", "telecom", "public_safety"}
    assert s["inputs"]["horizon_h"] == 12.0
    assert s["summary"]["assets_affected"] > 1          # the outage cascades beyond SUB_1


def test_optimizer_respects_budget_and_resources():
    out, _ = pipeline()
    o = out["optimizer"]
    used = o["budget_used"]
    assert used["cost"] <= BUDGET and used["resources_used"].get("crews", 0) <= LIMITS["crews"]
    assert o["comparison"]["objective_delta"] >= 0
    assert o["run_id"].startswith("opt_")


def test_saved_run_round_trips_and_briefing_validates():
    out, _ = pipeline()
    assert out["saved_run"]["run_id"] == out["optimizer"]["run_id"]
    b = out["briefing"]
    assert b["validation"]["ok"], b["validation"]["errors"]
    assert b["briefing_version"] == "briefing-v2"
    assert b["validation"]["numeric_tokens_checked"] > 20
    assert b["human_review"] in text_of(b)


def test_every_stage_output_is_free_of_unsupported_claims():
    out, _ = pipeline()
    for stage in ("hazard", "explain", "survival", "optimizer", "briefing"):
        cg.assert_clean(out[stage], stage)


def test_pipeline_is_repeatable():
    out1, _ = pipeline()
    with tempfile.TemporaryDirectory() as tmp:
        out2, _ = run_pipeline(tmp)
    assert out1["optimizer"]["run_id"] == out2["optimizer"]["run_id"]
    assert out1["briefing"]["briefing_id"] == out2["briefing"]["briefing_id"]
    assert out1["briefing"]["markdown"] == out2["briefing"]["markdown"]


# ---------------------------------------------------------------- the "gain 0.000" fix
def _brief_with_gain(gain):
    run = json.loads(json.dumps(pipeline()[0]["saved_run"]))
    assert run["selected_actions"], "fixture expectation: the demo run funds at least one action"
    run["selected_actions"][0]["marginal_gain_in_chosen_set"] = gain
    return run, bs.generate_briefing(run)


def _action_line(b):
    return next(s["text"] for s in b["statements"] if "modelled gain in the objective" in s["text"])


def test_tiny_gain_prints_under_0_001_not_zero():
    _, b = _brief_with_gain(0.0004)
    line = _action_line(b)
    assert "modelled gain in the objective under 0.001." in line, line
    assert "0.000" not in line
    assert b["validation"]["ok"], b["validation"]["errors"]


def test_tiny_negative_gain_is_not_shown_as_zero():
    _, b = _brief_with_gain(-0.0004)
    assert "under 0.001 (negative)" in _action_line(b) and b["validation"]["ok"]


def test_normal_and_zero_gains_keep_three_decimals():
    assert "objective 0.080." in _action_line(_brief_with_gain(0.08)[1])
    _, b = _brief_with_gain(0.0)
    assert "objective 0.000." in _action_line(b) and "-0.000" not in text_of(b)


def test_tiny_objective_delta_in_outcome_line():
    run = json.loads(json.dumps(pipeline()[0]["saved_run"]))
    run["comparison"]["objective_delta"] = 0.0003
    b = bs.generate_briefing(run)
    assert "(improvement of under 0.001)" in text_of(b) and b["validation"]["ok"], b["validation"]["errors"]


def test_changed_tiny_gain_is_caught_as_stale_evidence():
    run, b = _brief_with_gain(0.0004)
    run["selected_actions"][0]["marginal_gain_in_chosen_set"] = 0.002
    v = bs.validate_briefing(b, run)
    assert not v["ok"] and any("under 0.001" in e for e in v["errors"])


# ---------------------------------------------------------------- repo fixture + API (when available)
def test_repo_fallback_fixture_loads_if_present():
    if not hi.FIXTURE_PATH.exists():
        print("   SKIP: data/fixtures/hazards_fallback.json not present")
        return
    raw = hi.load_fixture()
    assert raw["data_kind"] in hi.DATA_KINDS
    with _Block():
        snap = hi.HazardService().get_current()
    assert snap["retrieval"]["status"] == "fallback_fixture" and snap["retrieval"]["banner"]
    cg.assert_clean(snap, "repo fixture snapshot")


def test_api_optimize_then_brief_offline():
    # FastAPI's TestClient needs an extra HTTP client package whose name depends on the Starlette version
    # (httpx, or httpx2 in newer releases). Missing it is a test-environment gap, not a backend bug, so SKIP.
    # The same routes are exercised over real HTTP by: python scripts/rehearse_demo.py --base-url <url>
    try:
        from fastapi.testclient import TestClient
        import main
        client = TestClient(main.app)
    except (ImportError, RuntimeError) as exc:
        reason = str(exc).strip().splitlines()[0][:120]
        print(f"   SKIP: FastAPI TestClient unavailable ({reason}). "
              "Use scripts/rehearse_demo.py --base-url instead.")
        return
    body = {"initial_failures": FAILURES, "budget": BUDGET, "resource_limits": LIMITS, "usci_weights": WEIGHTS}
    with _Block() as block:                     # TestClient is in-process; it must not touch the network
        r = client.post("/api/interventions/optimize", json=body)
        assert r.status_code == 200, r.text
        run_id = r.json()["run_id"]
        b = client.post("/api/briefings/generate", json={"run_id": run_id})
        assert b.status_code == 200, b.text
        bad = client.post("/api/briefings/generate", json=body)       # the Step 7 mix-up: wrong body
        assert bad.status_code == 422
        assert block.attempts == []
    assert b.json()["validation"]["ok"]
    cg.assert_clean(b.json(), "API briefing")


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
