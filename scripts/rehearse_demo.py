#!/usr/bin/env python3
"""
ResilMap 2.0 - Step 8: demo rehearsal for the 12-hour Mumbai crisis.

Runs the full demo chain several times, times every stage, checks the results are identical on every repeat,
scans every output for unsupported claims, and exits non-zero if anything fails.

Two modes (run from the project root):

    python scripts/rehearse_demo.py                    # in-process, OFFLINE (network blocked; hazard uses fallback)
    python scripts/rehearse_demo.py --repeats 5
    python scripts/rehearse_demo.py --live-hazard      # in-process, but let the hazard stage call the live APIs
    python scripts/rehearse_demo.py --base-url http://127.0.0.1:8001   # over HTTP against a running backend

Offline mode never touches the network, so it is the one to run before the demo on venue Wi-Fi.
HTTP mode exercises the same routes the judges see in /docs.
"""
import argparse
import json
import socket
import sys
import tempfile
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from services import claims_guard as cg  # noqa: E402

# The demo scenario (same body as the Step 6/7 Swagger runs).
FAILURES = [{"asset_id": "SUB_1", "at_hour": 0}]
BUDGET = 14
LIMITS = {"crews": 5}
WEIGHTS = {"healthcare": 0.4, "energy": 0.3, "water": 0.1, "telecom": 0.1, "public_safety": 0.1}
OPT_BODY = {"initial_failures": FAILURES, "budget": BUDGET, "resource_limits": LIMITS, "usci_weights": WEIGHTS}
STAGE_BUDGET_S = 10.0          # a stage slower than this is flagged: too slow to show live


# ---------------------------------------------------------------- helpers
class _NoNetwork:
    def __enter__(self):
        def deny(*a, **k):
            raise OSError("network blocked by rehearsal (offline mode)")
        self._saved = (socket.socket.connect, socket.create_connection, socket.getaddrinfo)
        socket.socket.connect = deny
        socket.create_connection = deny
        socket.getaddrinfo = deny
        return self

    def __exit__(self, *exc):
        socket.socket.connect, socket.create_connection, socket.getaddrinfo = self._saved
        return False


class _Nothing:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _timed(fn):
    t = time.perf_counter()
    out = fn()
    return out, time.perf_counter() - t


def _http(base, method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = Request(base.rstrip("/") + path, data=data, method=method,
                  headers={"Content-Type": "application/json", "Accept": "application/json"})
    try:
        with urlopen(req, timeout=120) as r:
            return json.loads(r.read().decode())
    except HTTPError as exc:
        raise RuntimeError(f"{method} {path} -> HTTP {exc.code}: {exc.read().decode()[:300]}") from None
    except URLError as exc:
        raise RuntimeError(f"{method} {path} -> cannot reach {base} ({exc.reason}). Is the backend running?") from None


# ---------------------------------------------------------------- one pass
def pass_in_process(live_hazard, runs_dir):
    from services import briefing_service as bs
    from services import cascade_engine as ce
    from services import hazard_ingestion as hi
    from services import intervention_optimizer as io
    from services import risk_explanation_service as rx
    from services import service_survival_service as ss
    from services.dependency_graph_service import load_graph

    stages = []
    with (_Nothing() if live_hazard else _NoNetwork()):
        hz, t = _timed(lambda: hi.HazardService().get_current())       # fresh service: no cache between passes
        stages.append(("1 hazard snapshot", t, hz, f"status={hz['retrieval']['status']}, "
                       f"kind={hz['retrieval']['data_kind']}"))
    with _NoNetwork():                                                  # everything after hazards is offline
        graph, t = _timed(lambda: load_graph(include_scenario=True))
        stages.append(("2 dependency graph", t, None, f"{len(graph.nodes)} nodes"))
        ex, t = _timed(lambda: rx.explain_asset_risk("SUB_1", rx.hazards_from_snapshot(hz)))
        stages.append(("3 explain SUB_1 risk", t, ex, f"{len(ex['hazards'])} active hazard(s)"))
        sv, t = _timed(lambda: ss.run_full(graph, FAILURES, usci_weights=WEIGHTS, save=False))
        stages.append(("4 cascade + survival", t, sv, f"{sv['summary']['assets_affected']} assets affected, "
                       f"min USCI {sv['service_survival']['usci']['minimum']:.3f}"))
        op, t = _timed(lambda: io.optimize(graph, FAILURES, BUDGET, LIMITS, usci_weights=WEIGHTS,
                                           save=True, runs_dir=runs_dir))
        stages.append(("5 optimize (budget 14)", t, op, _opt_note(op)))
        br, t = _timed(lambda: bs.generate_briefing(ce.load_run(op["run_id"], runs_dir)))
        stages.append(("6 briefing", t, br, _brief_note(br)))
    return stages, op["run_id"], br["briefing_id"], br["markdown"]


def pass_http(base):
    stages = []
    h, t = _timed(lambda: _http(base, "GET", "/health"))
    stages.append(("0 health", t, None, h.get("status")))
    ex, t = _timed(lambda: _http(base, "POST", "/api/risk/explain", {"asset_id": "SUB_1", "use_current_hazards": True}))
    ev = ex["hazards"][0]["components"]["hazard"]["evidence"] if ex.get("hazards") else {}
    stages.append(("1 explain SUB_1 (current hazards)", t, ex,
                   f"hazard status={ev.get('retrieval_status', 'n/a')}"))
    sv, t = _timed(lambda: _http(base, "POST", "/api/simulations/run",
                                 {"initial_failures": FAILURES, "usci_weights": WEIGHTS}))
    stages.append(("2 cascade + survival", t, sv, f"{sv['summary']['assets_affected']} assets affected, "
                   f"run {sv['run_id']}"))
    op, t = _timed(lambda: _http(base, "POST", "/api/interventions/optimize", OPT_BODY))
    stages.append(("3 optimize (budget 14)", t, op, _opt_note(op)))
    br, t = _timed(lambda: _http(base, "POST", "/api/briefings/generate", {"run_id": op["run_id"]}))
    stages.append(("4 briefing", t, br, _brief_note(br)))
    return stages, op["run_id"], br["briefing_id"], br["markdown"]


def _opt_note(op):
    c = op["comparison"]
    return (f"{len(op['selected_actions'])} action(s), cost {op['budget_used']['cost']:g} of {BUDGET}, "
            f"mean USCI {op['baseline']['objective_value']:.3f} -> {op['intervention']['objective_value']:.3f} "
            f"(delta {c['objective_delta']:+.3f}), run {op['run_id']}")


def _brief_note(br):
    v = br["validation"]
    return f"validation ok={v['ok']}, {v['statements_checked']} statements, {v['numeric_tokens_checked']} numbers"


# ---------------------------------------------------------------- main
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--live-hazard", action="store_true", help="in-process mode: allow live hazard API calls")
    ap.add_argument("--base-url", help="HTTP mode: e.g. http://127.0.0.1:8001")
    ap.add_argument("--show-briefing", action="store_true", help="print the briefing markdown at the end")
    args = ap.parse_args(argv)

    mode = f"HTTP {args.base_url}" if args.base_url else ("in-process, live hazard" if args.live_hazard
                                                         else "in-process, OFFLINE")
    print(f"ResilMap demo rehearsal - 12-hour Mumbai crisis (SUB_1 outage at hour 0) - {mode}")
    problems, fingerprints, last_md = [], [], None

    for i in range(1, args.repeats + 1):
        print(f"\nPass {i}/{args.repeats}")
        try:
            if args.base_url:
                stages, run_id, brief_id, md = pass_http(args.base_url)
            else:
                with tempfile.TemporaryDirectory() as tmp:
                    stages, run_id, brief_id, md = pass_in_process(args.live_hazard, tmp)
        except Exception as exc:                                       # noqa: BLE001
            problems.append(f"pass {i} crashed: {exc!r}")
            print(f"  CRASH: {exc!r}")
            continue
        for name, secs, output, note in stages:
            flag = ""
            if secs > STAGE_BUDGET_S:
                flag = "  SLOW"
                problems.append(f"pass {i}: {name} took {secs:.1f}s (> {STAGE_BUDGET_S:.0f}s)")
            if output is not None:
                found = cg.scan(output)
                if found:
                    flag += f"  CLAIMS x{len(found)}"
                    problems.append(f"pass {i}: {name}: " + "; ".join(
                        f"{v['where']} [{v['rule']}] '{v['match']}'" for v in found[:5]))
            print(f"  {name:<34} {secs:6.2f}s  {note}{flag}")
        if "validation ok=False" in stages[-1][3]:
            problems.append(f"pass {i}: briefing failed validation")
        fingerprints.append((run_id, brief_id, md))
        last_md = md

    if len({f for f in fingerprints}) > 1:
        problems.append("results differ between passes: " + ", ".join(f"{r}/{b}" for r, b, _ in fingerprints))
    elif fingerprints:
        print(f"\nRepeatable: all {len(fingerprints)} passes gave run {fingerprints[0][0]} and "
              f"briefing {fingerprints[0][1]} (identical text).")

    if args.show_briefing and last_md:
        print("\n" + last_md)

    if problems:
        print("\nREHEARSAL FAILED:")
        for p in problems:
            print("  - " + p)
        return 1
    print("REHEARSAL PASSED: no crash, no slow stage, no unsupported-claim wording, results repeatable.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
