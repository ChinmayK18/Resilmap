"""
ResilMap 2.0 - Step 4: time-stepped cascade engine with a service survival clock.

Question answered: "If these assets fail at these hours, which dependent services degrade or stop,
and WHEN?"  It is a deterministic what-if simulation, NOT a prediction. Nothing here estimates the
probability that anything fails.

How it works (all rules are data, see IMPACT_RULES and BACKUP_HOURS_BY_TYPE):
  * An asset depends on suppliers through edges. Edges into the same asset with the same
    (dependency_type, impact_rule) form a SUPPLY GROUP.
  * A group is considered LOST once ALL its suppliers have failed (suppliers in one group are
    redundant: any one surviving supplier keeps the group alive).
  * The group's rule then applies after a delay: `power_loss_after_backup` waits for the asset's
    backup hours, then drops availability to 0.2; `supply_loss_degrades_service` acts at once and
    drops availability to 0.6.
  * Availability of an asset = lowest factor among its lost groups (1.0 if none), or 0 after an
    initial failure. An asset is "failed" below 0.5 and "degraded" below 1.0.
  * Failure times are solved as a fixed point, so multi-tier chains and cycles both terminate.
  * Restoration/repair is not modelled: once down within the horizon, an asset stays down.

Every number that is a modelling choice (backup hours, residual factors, the 0.5 threshold) is
labelled "assumed" in the output. Edge evidence labels (verified / inferred / scenario) are carried
through, so a result that rests on a proximity-inferred link says so.

Pure Python (no web framework). Deterministic: same inputs -> same output and same run_id.
"""
import hashlib
import json
import math
from pathlib import Path

from services.dependency_graph_service import EVIDENCE_RANK, PROJECT_ROOT

INF = math.inf
FAILED_BELOW = 0.5            # availability under this = "failed"   (assumed)
DEFAULT_TIME_STEPS = (0, 2, 4, 8, 12)
RUNS_DIR = PROJECT_ROOT / "data" / "runs"
ENGINE_VERSION = "cascade-v1"

# Rules live here as DATA, keyed by the impact_rule written on each edge.
IMPACT_RULES = {
    "power_loss_after_backup": {
        "delay": "backup_hours", "factor": 0.2,
        "description": "Supply lost -> asset runs on backup for its backup hours -> then drops to 0.2 availability.",
        "provenance": "assumed"},
    "supply_loss_degrades_service": {
        "delay": 0, "factor": 0.6,
        "description": "Supply lost -> service immediately drops to 0.6 availability.",
        "provenance": "assumed"},
}
# Hours an asset can run after losing power. Illustrative assumptions, NOT surveyed values.
BACKUP_HOURS_BY_TYPE = {"Hospital": 8.0, "Pumping Station": 4.0, "Telecom Tower": 4.0, "Fire Station": 12.0}
DEFAULT_BACKUP_HOURS = 0.0    # unknown asset type: assume NO backup (the conservative choice)


class CascadeInputError(ValueError):
    """The scenario or graph cannot be simulated; nothing is computed."""


# ---------------------------------------------------------------- input handling
def _normalise_inputs(graph, initial_failures, time_steps, backup_by_type, backup_by_asset, protected_supply=None):
    if not initial_failures:
        raise CascadeInputError("Provide at least one initial failure (asset_id and at_hour).")
    failures = {}
    for f in initial_failures:
        aid, at = f["asset_id"], float(f.get("at_hour", 0))
        if aid not in graph.nodes:
            raise CascadeInputError(f"Unknown asset '{aid}' in initial_failures.")
        if at < 0 or not math.isfinite(at):
            raise CascadeInputError(f"at_hour for '{aid}' must be a finite number >= 0.")
        failures[aid] = min(at, failures.get(aid, INF))
    steps = sorted({float(t) for t in (DEFAULT_TIME_STEPS if time_steps is None else time_steps)})
    if not steps or steps[0] < 0 or any(not math.isfinite(t) for t in steps):
        raise CascadeInputError("time_steps must be a non-empty list of finite hours >= 0.")
    by_type = {**BACKUP_HOURS_BY_TYPE, **(backup_by_type or {})}
    by_asset = dict(backup_by_asset or {})
    for label, table in (("backup_hours_by_type", by_type), ("backup_hours_by_asset", by_asset)):
        for k, v in table.items():
            if not isinstance(v, (int, float)) or v < 0 or not math.isfinite(v):
                raise CascadeInputError(f"{label}['{k}'] must be a number >= 0.")
    for aid in by_asset:
        if aid not in graph.nodes:
            raise CascadeInputError(f"backup_hours_by_asset names unknown asset '{aid}'.")
    for e in graph.edges:
        if e["impact_rule"] not in IMPACT_RULES:
            raise CascadeInputError(f"edge {e['edge_id']}: unknown impact_rule '{e['impact_rule']}'. "
                                    f"Known rules: {sorted(IMPACT_RULES)}")
    protected = set()
    for item in (protected_supply or []):
        aid, dep = item
        if aid not in graph.nodes:
            raise CascadeInputError(f"protected_supply names unknown asset '{aid}'.")
        protected.add((aid, dep))
    return failures, steps, by_type, by_asset, protected


def _backup_hours(graph, aid, by_type, by_asset):
    if aid in by_asset:
        return float(by_asset[aid]), "asset override"
    atype = graph.nodes[aid]["asset_type"]
    if atype in by_type:
        return float(by_type[atype]), "assumed by asset type"
    return DEFAULT_BACKUP_HOURS, "assumed: no backup for unknown asset type"


def graph_fingerprint(graph):
    rows = sorted(f"{e['edge_id']}|{e['from_asset_id']}|{e['to_asset_id']}|{e['dependency_type']}|"
                  f"{e['impact_rule']}|{e['evidence_status']}" for e in graph.edges)
    return hashlib.sha256("\n".join(rows).encode()).hexdigest()[:16]


# ---------------------------------------------------------------- core solver
def _supply_groups(graph):
    groups = {}
    for e in graph.edges:
        groups.setdefault((e["to_asset_id"], e["dependency_type"], e["impact_rule"]), []).append(e)
    return groups


def _events_for(node_groups, fail_time, graph, by_type, by_asset, aid, protected=frozenset()):
    """Availability-drop events for one asset, given current supplier failure times."""
    events = []
    for (dep_type, rule_name), edges in node_groups:
        if (aid, dep_type) in protected:          # an intervention keeps this supply alive
            continue
        lost_at = max(fail_time[e["from_asset_id"]] for e in edges)   # all suppliers must be down
        if lost_at == INF:
            continue
        rule = IMPACT_RULES[rule_name]
        if rule["delay"] == "backup_hours":
            delay, basis = _backup_hours(graph, aid, by_type, by_asset)
        else:
            delay, basis = float(rule["delay"]), "rule"
        events.append({"at": lost_at + delay, "factor": rule["factor"], "supply_lost_at": lost_at,
                       "delay_h": delay, "delay_basis": basis, "dependency_type": dep_type,
                       "impact_rule": rule_name, "edges": edges})
    return events


def _weakest(statuses):
    statuses = [s for s in statuses if s is not None]
    return min(statuses, key=EVIDENCE_RANK.get) if statuses else None


def run_cascade(graph, initial_failures, time_steps=None, backup_hours_by_type=None,
                backup_hours_by_asset=None, protected_supply=None, with_paths=True):
    failures, steps, by_type, by_asset, protected = _normalise_inputs(
        graph, initial_failures, time_steps, backup_hours_by_type, backup_hours_by_asset, protected_supply)
    horizon = steps[-1]

    groups_by_node = {}
    for (to_id, dep_type, rule_name), edges in _supply_groups(graph).items():
        groups_by_node.setdefault(to_id, []).append(((dep_type, rule_name), edges))

    # ---- fixed point: failure times only ever decrease from infinity, so this terminates
    fail_time = {aid: INF for aid in graph.nodes}
    for aid, at in failures.items():
        fail_time[aid] = at
    for _ in range(len(graph.nodes) + 2):
        changed = False
        for aid, node_groups in groups_by_node.items():
            for ev in _events_for(node_groups, fail_time, graph, by_type, by_asset, aid, protected):
                if ev["factor"] < FAILED_BELOW and ev["at"] < fail_time[aid]:
                    fail_time[aid] = ev["at"]
                    changed = True
        if not changed:
            break
    else:                                                    # pragma: no cover - defensive
        raise CascadeInputError("Cascade did not converge.")

    # ---- per-asset events from the converged times
    all_events = {aid: _events_for(g, fail_time, graph, by_type, by_asset, aid, protected)
                  for aid, g in groups_by_node.items()}

    def availability_at(aid, t):
        a = 1.0
        if aid in failures and failures[aid] <= t:
            a = 0.0
        for ev in all_events.get(aid, ()):
            if ev["at"] <= t:
                a = min(a, ev["factor"])
        return a

    # ---- causal evidence: weakest LINK evidence along the chain that caused each failure
    memo, busy = {}, set()

    def chain_evidence(aid):
        if aid in memo:
            return memo[aid]
        if aid in busy:
            return None
        busy.add(aid)
        result = None
        fails = [ev for ev in all_events.get(aid, ()) if ev["factor"] < FAILED_BELOW]
        if fails and not (aid in failures and failures[aid] <= min(ev["at"] for ev in fails)):
            ev = min(fails, key=lambda x: x["at"])
            parts = [e["evidence_status"] for e in ev["edges"]]
            parts += [chain_evidence(e["from_asset_id"]) for e in ev["edges"]]
            result = _weakest(parts)
        busy.discard(aid)
        memo[aid] = result
        return result

    # ---- tiers: fewest hops from any initial failure
    tier = {aid: 0 for aid in failures}
    for start in failures:
        for d in graph.downstream(start):
            tier[d["asset_id"]] = min(tier.get(d["asset_id"], d["tier"]), d["tier"])

    affected = []
    for aid, node in graph.nodes.items():
        evs = [ev for ev in all_events.get(aid, ()) if ev["at"] <= horizon]
        initial = aid in failures and failures[aid] <= horizon
        if not evs and not initial:
            continue
        degraded_at = min([ev["at"] for ev in evs] + ([failures[aid]] if initial else []))
        failed_at = fail_time[aid] if fail_time[aid] <= horizon else None
        causes = [{"dependency_type": ev["dependency_type"], "impact_rule": ev["impact_rule"],
                   "suppliers": [e["from_asset_id"] for e in ev["edges"]],
                   "edge_ids": [e["edge_id"] for e in ev["edges"]],
                   "supply_lost_at_h": ev["supply_lost_at"], "delay_h": ev["delay_h"],
                   "delay_basis": ev["delay_basis"], "availability_after": ev["factor"],
                   "takes_effect_at_h": ev["at"],
                   "link_evidence": _weakest([e["evidence_status"] for e in ev["edges"]])}
                  for ev in sorted(evs, key=lambda x: x["at"])]
        affected.append({
            "asset_id": aid, "name": node["name"], "asset_type": node["asset_type"],
            "sector": node["sector"], "is_scenario": node["is_scenario"],
            "tier": tier.get(aid), "initial_failure": aid in failures,
            "initial_failure_at_h": failures.get(aid),
            "degraded_at_h": degraded_at, "failed_at_h": failed_at,
            "survives_horizon": failed_at is None,
            "availability_by_step": {_key(t): availability_at(aid, t) for t in steps},
            "causes": causes, "chain_evidence": chain_evidence(aid),
        })
    affected_ids = {a["asset_id"] for a in affected}
    for a in affected:                                       # causal routes, only through affected assets
        a["causal_paths"] = ([] if a["initial_failure"] or not with_paths
                             else _causal_paths(graph, failures, a["asset_id"], affected_ids))
    affected.sort(key=lambda a: (INF if a["failed_at_h"] is None else a["failed_at_h"],
                                 a["degraded_at_h"], a["asset_id"]))

    return {
        "engine_version": ENGINE_VERSION,
        "kind": "what-if simulation under stated assumptions; not a prediction and not a probability",
        "inputs": {
            "initial_failures": [{"asset_id": a, "at_hour": h, "basis": "assumed scenario failure "
                                  "(not predicted from hazard data)"} for a, h in sorted(failures.items())],
            "time_steps_h": steps, "horizon_h": horizon,
            "backup_hours_by_type": {k: by_type[k] for k in sorted(by_type)},
            "backup_hours_by_asset": {k: by_asset[k] for k in sorted(by_asset)},
            "protected_supply": sorted([a, d] for a, d in protected),
            "graph_fingerprint": graph_fingerprint(graph),
        },
        "model_rules": {
            "failed_below_availability": FAILED_BELOW,
            "impact_rules": IMPACT_RULES,
            "supply_group": "edges into one asset with the same dependency_type and impact_rule; the group "
                            "is lost only when ALL of its suppliers have failed",
            "restoration": "not modelled",
            "provenance": "assumed",
        },
        "timeline": _timeline(graph, affected, steps),
        "failure_order": [{"asset_id": a["asset_id"], "failed_at_h": a["failed_at_h"]}
                          for a in affected if a["failed_at_h"] is not None],
        "affected_assets": affected,
        "summary": _summary(affected, horizon),
        "evidence_legend": {"verified": "confirmed link", "inferred": "proximity-based, NOT a confirmed "
                            "connection", "scenario": "scenario-defined, illustrative"},
    }


def _causal_paths(graph, failures, target, affected_ids, limit=5):
    """Cycle-free routes from an initial failure to `target` whose every asset was itself affected.
    Shortest first, at most `limit`. Each route keeps the weakest evidence on its links."""
    paths = []
    for start in sorted(failures):
        for p in graph.simple_paths(start, target):
            if all(n in affected_ids for n in p["path"]):
                paths.append({"path": p["path"], "edge_ids": p["edge_ids"],
                              "weakest_evidence": p["weakest_evidence"]})
    paths.sort(key=lambda x: (len(x["path"]), x["path"]))
    return paths[:limit]


def _key(t):
    return str(int(t)) if float(t).is_integer() else str(t)


def _timeline(graph, affected, steps):
    out = []
    for t in steps:
        failed = [a["asset_id"] for a in affected if a["availability_by_step"][_key(t)] < FAILED_BELOW]
        degraded = [a["asset_id"] for a in affected
                    if FAILED_BELOW <= a["availability_by_step"][_key(t)] < 1.0]
        by_sector = {}
        for a in affected:
            v = a["availability_by_step"][_key(t)]
            if v < 1.0:
                s = by_sector.setdefault(a["sector"], {"failed": 0, "degraded": 0})
                s["failed" if v < FAILED_BELOW else "degraded"] += 1
        out.append({"hour": t, "failed_count": len(failed), "degraded_count": len(degraded),
                    "failed": failed, "degraded": degraded, "by_sector": by_sector})
    return out


def _summary(affected, horizon):
    failed = [a for a in affected if a["failed_at_h"] is not None]
    return {"assets_affected": len(affected),
            "assets_failed_within_horizon": len(failed),
            "assets_degraded_only": len(affected) - len(failed),
            "first_cascade_failure_h": min((a["failed_at_h"] for a in failed if not a["initial_failure"]),
                                           default=None),
            "uses_inferred_links": any(a["chain_evidence"] == "inferred" for a in affected),
            "uses_scenario_links": any(a["chain_evidence"] == "scenario" for a in affected),
            "horizon_h": horizon}


# ---------------------------------------------------------------- reproducibility
def run_id_for(result):
    """Stable id from inputs + rules + graph fingerprint (not from the output)."""
    blob = json.dumps({"i": result["inputs"], "r": result["model_rules"], "v": result["engine_version"]},
                      sort_keys=True, default=str)
    return "run_" + hashlib.sha256(blob.encode()).hexdigest()[:12]


def save_run(result, runs_dir=RUNS_DIR):
    d = Path(runs_dir)
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{result['run_id']}.json").write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")


def run_and_record(graph, initial_failures, time_steps=None, backup_hours_by_type=None,
                   backup_hours_by_asset=None, save=True, runs_dir=RUNS_DIR):
    result = run_cascade(graph, initial_failures, time_steps, backup_hours_by_type, backup_hours_by_asset)
    result["run_id"] = run_id_for(result)
    if save:
        save_run(result, runs_dir)
    return result


def load_run(run_id, runs_dir=RUNS_DIR):
    if not run_id.replace("_", "").isalnum():
        raise FileNotFoundError("invalid run id")
    path = Path(runs_dir) / f"{run_id}.json"
    if not path.exists():
        raise FileNotFoundError(f"No saved run '{run_id}'.")
    return json.loads(path.read_text(encoding="utf-8"))
