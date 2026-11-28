"""
ResilMap 2.0 - Step 6: budget-constrained intervention selection with baseline vs intervention comparison.

Question answered: "Given this hypothetical outage and a stated budget, which actions preserve the most
service, and by how much?"  Benefits are MODELLED outcomes under assumptions, not forecasts.

Method (every step is deterministic and reproducible):
  1. Run the BASELINE: Step 4 cascade + Step 5 service survival/USCI, no actions.
  2. Build candidate actions from the catalog (data, see DEFAULT_CATALOG). An action reaches an asset only
     if its lead time is no later than that asset's baseline time-to-failure; otherwise it is rejected.
  3. Drop candidates with no modelled benefit. If more than `max_candidates` remain, keep the best by
     standalone gain per cost (a SCREENING HEURISTIC; the output says so).
  4. Search EVERY feasible subset of the kept candidates (budget, resource limits, one action per target),
     re-running the real cascade for each. This is exact within the kept candidates, not a greedy guess.
  5. Report baseline vs intervention (per-service availability, survival times, USCI), selected actions with
     their marginal contribution, and every rejected action with its reason.

Objectives (all computed exactly from the piecewise-constant USCI curve):
  mean_usci (default): time-averaged USCI over the horizon | final_usci | min_usci

Costs, crew needs, lead times and effect sizes in the default catalog are ASSUMED placeholders.
Pure Python; no web framework.
"""
import hashlib
import itertools
import json
import math

from services import cascade_engine as ce
from services import service_survival_service as ss

ENGINE_VERSION = "optimizer-v2"
DEFAULT_MIN_GAIN = 0.001      # materiality threshold on standalone objective gain (assumed; set 0 to disable)
REJECTED_PER_REASON = 10       # rows listed per rejection reason unless include_all_rejected
OBJECTIVES = ("mean_usci", "final_usci", "min_usci")
MAX_CANDIDATES_LIMIT = 16
MAX_EVALUATIONS = 20000
EPS = 1e-9

# Catalog = data. Costs are unit-less "cost units"; none of these numbers come from a real price list.
DEFAULT_CATALOG = [
    {"action_id": "fuel_reserve", "name": "Extend hospital fuel reserve",
     "eligible_targets": {"asset_types": ["Hospital"]},
     "cost": 2.0, "resource_requirements": {"crews": 1}, "lead_time_h": 2.0,
     "effect_model": {"type": "extend_backup", "hours": 12.0},
     "evidence_basis": "assumed", "constraints": {"max_per_target": 1}},
    {"action_id": "backup_top_up", "name": "Battery / fuel top-up for pump, tower or fire station",
     "eligible_targets": {"asset_types": ["Pumping Station", "Telecom Tower", "Fire Station"]},
     "cost": 1.5, "resource_requirements": {"crews": 1}, "lead_time_h": 2.0,
     "effect_model": {"type": "extend_backup", "hours": 8.0},
     "evidence_basis": "assumed", "constraints": {"max_per_target": 1}},
    {"action_id": "mobile_generator", "name": "Deploy a mobile generator at one site",
     "eligible_targets": {"asset_types": ["Hospital", "Pumping Station", "Telecom Tower", "Fire Station"]},
     "cost": 5.0, "resource_requirements": {"crews": 2}, "lead_time_h": 6.0,
     "effect_model": {"type": "protect_supply", "dependency_type": "power_supply"},
     "evidence_basis": "assumed", "constraints": {"max_per_target": 1}},
    {"action_id": "feeder_restoration", "name": "Restore power to a substation's dependents via an alternate feed",
     "eligible_targets": {"asset_types": ["Substation"]},
     "cost": 12.0, "resource_requirements": {"crews": 4}, "lead_time_h": 6.0,
     "effect_model": {"type": "protect_downstream", "dependency_type": "power_supply"},
     "evidence_basis": "assumed", "constraints": {"max_per_target": 1}},
]
EFFECT_TYPES = ("extend_backup", "protect_supply", "protect_downstream")
CATALOG_FIELDS = ("action_id", "name", "eligible_targets", "cost", "resource_requirements", "lead_time_h",
                  "effect_model", "evidence_basis", "constraints")


class OptimizerInputError(ValueError):
    """The optimization request is invalid; nothing is computed."""


# ---------------------------------------------------------------- validation
def validate_catalog(catalog):
    if not catalog:
        raise OptimizerInputError("The action catalog is empty.")
    seen = set()
    for a in catalog:
        missing = [f for f in CATALOG_FIELDS if f not in a]
        if missing:
            raise OptimizerInputError(f"catalog action {a.get('action_id')!r} is missing fields: {missing}")
        if a["action_id"] in seen:
            raise OptimizerInputError(f"duplicate action_id {a['action_id']!r}")
        seen.add(a["action_id"])
        if not isinstance(a["cost"], (int, float)) or a["cost"] < 0 or not math.isfinite(a["cost"]):
            raise OptimizerInputError(f"{a['action_id']}: cost must be a number >= 0")
        if not isinstance(a["lead_time_h"], (int, float)) or a["lead_time_h"] < 0:
            raise OptimizerInputError(f"{a['action_id']}: lead_time_h must be a number >= 0")
        if any((not isinstance(v, (int, float))) or v < 0 for v in a["resource_requirements"].values()):
            raise OptimizerInputError(f"{a['action_id']}: resource_requirements must be numbers >= 0")
        em = a["effect_model"]
        if em.get("type") not in EFFECT_TYPES:
            raise OptimizerInputError(f"{a['action_id']}: effect_model.type must be one of {EFFECT_TYPES}")
        if em["type"] == "extend_backup" and not (isinstance(em.get("hours"), (int, float)) and em["hours"] > 0):
            raise OptimizerInputError(f"{a['action_id']}: extend_backup needs hours > 0")
        if em["type"] != "extend_backup" and not em.get("dependency_type"):
            raise OptimizerInputError(f"{a['action_id']}: {em['type']} needs a dependency_type")
        if not a["eligible_targets"].get("asset_types") and not a["eligible_targets"].get("asset_ids"):
            raise OptimizerInputError(f"{a['action_id']}: eligible_targets needs asset_types or asset_ids")


def _validate_request(budget, resource_limits, objective, max_candidates, min_gain=DEFAULT_MIN_GAIN):
    if not isinstance(min_gain, (int, float)) or min_gain < 0 or not math.isfinite(min_gain):
        raise OptimizerInputError("min_gain must be a number >= 0.")
    if not isinstance(budget, (int, float)) or budget < 0 or not math.isfinite(budget):
        raise OptimizerInputError("budget must be a number >= 0.")
    if objective not in OBJECTIVES:
        raise OptimizerInputError(f"objective must be one of {OBJECTIVES}.")
    if not isinstance(max_candidates, int) or not (1 <= max_candidates <= MAX_CANDIDATES_LIMIT):
        raise OptimizerInputError(f"max_candidates must be an integer from 1 to {MAX_CANDIDATES_LIMIT}.")
    for k, v in (resource_limits or {}).items():
        if not isinstance(v, (int, float)) or v < 0:
            raise OptimizerInputError(f"resource_limits['{k}'] must be a number >= 0.")


# ---------------------------------------------------------------- evaluation
def _objective_value(usci_curve, horizon, objective):
    pts = [(c["hour"], c["usci"]) for c in usci_curve]
    if objective == "min_usci":
        return min(v for _, v in pts)
    if objective == "final_usci":
        return pts[-1][1]
    if horizon <= 0:
        return pts[0][1]
    area = 0.0
    for i, (t, v) in enumerate(pts):
        nxt = pts[i + 1][0] if i + 1 < len(pts) else horizon
        area += v * (nxt - t)
    return area / horizon


def _apply(actions):
    """Combine chosen action instances into engine inputs: backup overrides + protected supplies."""
    extra_backup, protected = {}, set()
    for act in actions:
        for aid, delta in act["effects"].get("extend_backup", {}).items():
            extra_backup[aid] = extra_backup.get(aid, 0.0) + delta
        for aid, dep in act["effects"].get("protect_supply", []):
            protected.add((aid, dep))
    return extra_backup, protected


class _Evaluator:
    def __init__(self, graph, failures, time_steps, by_type, by_asset, thresholds, weights, objective):
        self.graph, self.failures, self.time_steps = graph, failures, time_steps
        self.by_type, self.by_asset = by_type, by_asset
        self.default_threshold, self.service_thresholds, self.weights = thresholds[0], thresholds[1], weights
        self.objective = objective
        self.merged_type = {**ce.BACKUP_HOURS_BY_TYPE, **(by_type or {})}
        self.cache, self.evaluations = {}, 0

    def base_backup(self, aid):
        return ce._backup_hours(self.graph, aid, self.merged_type, self.by_asset or {})[0]

    def run(self, actions, with_paths=False):
        extra, protected = _apply(actions)
        by_asset = dict(self.by_asset or {})
        for aid, delta in extra.items():
            by_asset[aid] = self.base_backup(aid) + delta
        cascade = ce.run_cascade(self.graph, self.failures, self.time_steps, self.by_type, by_asset or None,
                                 sorted(protected), with_paths=with_paths)
        survival = ss.compute_service_survival(self.graph, cascade, self.default_threshold,
                                               self.service_thresholds, self.weights)
        return cascade, survival

    def score(self, actions):
        key = tuple(sorted(a["instance_id"] for a in actions))
        if key not in self.cache:
            self.evaluations += 1
            cascade, survival = self.run(actions)
            self.cache[key] = _objective_value(survival["usci"]["curve"], cascade["inputs"]["horizon_h"],
                                               self.objective)
        return self.cache[key]


# ---------------------------------------------------------------- candidate generation
def _needed_by(rec):
    """Hour by which help must arrive: the baseline failure time, else first degradation."""
    return rec["failed_at_h"] if rec["failed_at_h"] is not None else rec["degraded_at_h"]


def _targets_of(template, graph):
    et = template["eligible_targets"]
    ids = set(et.get("asset_ids", []))
    types = set(et.get("asset_types", []))
    return sorted(aid for aid, n in graph.nodes.items() if aid in ids or n["asset_type"] in types)


def _build_candidates(graph, catalog, baseline, failures):
    affected = {a["asset_id"]: a for a in baseline["affected_assets"]}
    candidates, rejected, unaffected = [], [], 0
    for tpl in catalog:
        em, lead = tpl["effect_model"], float(tpl["lead_time_h"])
        for target in _targets_of(tpl, graph):
            base = {"action_id": tpl["action_id"], "name": tpl["name"], "target": target,
                    "instance_id": f"{tpl['action_id']}:{target}", "cost": float(tpl["cost"]),
                    "resources": dict(tpl["resource_requirements"]), "lead_time_h": lead,
                    "evidence_basis": tpl["evidence_basis"], "effect_model": em,
                    "max_per_target": tpl["constraints"].get("max_per_target", 1)}
            if em["type"] == "protect_downstream":
                deps = [e["to_asset_id"] for e in graph.out_edges(target) if e["dependency_type"] == em["dependency_type"]]
                reach = sorted({d for d in deps if d in affected and not affected[d]["initial_failure"]})
                if not reach:
                    unaffected += 1
                    continue
                in_time = [d for d in reach if lead <= _needed_by(affected[d]) + EPS]
                late = [d for d in reach if d not in in_time]
                if not in_time:
                    rejected.append({**_brief(base), "reason": "ineligible: lead time "
                                     f"{lead:g} h is later than every dependent's time to failure"})
                    continue
                base["effects"] = {"protect_supply": [(d, em["dependency_type"]) for d in in_time]}
                base["reaches"] = in_time
                base["too_late_for"] = late
            else:
                rec = affected.get(target)
                if rec is None:
                    unaffected += 1                              # no failure in baseline -> nothing to protect
                    continue
                if rec["initial_failure"]:
                    rejected.append({**_brief(base), "reason": "ineligible: asset is the assumed initial failure"})
                    continue
                needed = _needed_by(rec)
                if lead > needed + EPS:
                    rejected.append({**_brief(base), "reason": f"ineligible: lead time {lead:g} h is later than "
                                     f"the asset's baseline time to failure ({needed:g} h)"})
                    continue
                base["reaches"], base["too_late_for"] = [target], []
                base["effects"] = ({"extend_backup": {target: float(em["hours"])}} if em["type"] == "extend_backup"
                                   else {"protect_supply": [(target, em["dependency_type"])]})
            candidates.append(base)
    return candidates, rejected, unaffected


def _brief(c):
    return {"action_id": c["action_id"], "target": c["target"], "cost": c["cost"],
            "lead_time_h": c["lead_time_h"]}


# ---------------------------------------------------------------- search
def _search(candidates, budget, limits, evaluator, baseline_score):
    """Exhaustive depth-first search over feasible subsets (budget, resources, one action per target)."""
    best = {"score": baseline_score, "set": [], "cost": 0.0}
    stats = {"feasible_subsets_evaluated": 0}

    def better(score, subset, cost):
        if score > best["score"] + EPS:
            return True
        if abs(score - best["score"]) <= EPS:
            if cost < best["cost"] - EPS:
                return True
            if abs(cost - best["cost"]) <= EPS:
                return (len(subset), sorted(a["instance_id"] for a in subset)) < \
                       (len(best["set"]), sorted(a["instance_id"] for a in best["set"]))
        return False

    def walk(i, chosen, cost, used, targets):
        if i == len(candidates):
            if stats["feasible_subsets_evaluated"] >= MAX_EVALUATIONS:
                raise OptimizerInputError("Search space too large; lower max_candidates.")
            stats["feasible_subsets_evaluated"] += 1
            score = evaluator.score(chosen)
            if better(score, chosen, cost):
                best.update(score=score, set=list(chosen), cost=cost)
            return
        c = candidates[i]
        walk(i + 1, chosen, cost, used, targets)                                  # skip it
        new_cost = cost + c["cost"]
        if new_cost > budget + EPS or targets.get(c["target"], 0) >= c["max_per_target"]:
            return
        new_used = dict(used)
        for r, v in c["resources"].items():
            new_used[r] = new_used.get(r, 0.0) + v
            if r in limits and new_used[r] > limits[r] + EPS:
                return
        t2 = dict(targets)
        t2[c["target"]] = t2.get(c["target"], 0) + 1
        walk(i + 1, chosen + [c], new_cost, new_used, t2)                         # take it

    walk(0, [], 0.0, {}, {})
    return best, stats


# ---------------------------------------------------------------- public entry point
def optimize(graph, initial_failures, budget, resource_limits=None, objective="mean_usci", max_candidates=12,
             time_steps=None, backup_hours_by_type=None, backup_hours_by_asset=None,
             default_threshold=ss.DEFAULT_THRESHOLD, service_thresholds=None, usci_weights=None,
             catalog=None, save=True, runs_dir=ce.RUNS_DIR, min_gain=DEFAULT_MIN_GAIN, include_all_rejected=False):
    _validate_request(budget, resource_limits, objective, max_candidates, min_gain)
    catalog = catalog if catalog is not None else DEFAULT_CATALOG
    validate_catalog(catalog)
    limits = dict(resource_limits or {})

    ev = _Evaluator(graph, initial_failures, time_steps, backup_hours_by_type, backup_hours_by_asset,
                    (default_threshold, service_thresholds), usci_weights, objective)
    base_cascade, base_survival = ev.run([], with_paths=False)
    horizon = base_cascade["inputs"]["horizon_h"]
    base_score = _objective_value(base_survival["usci"]["curve"], horizon, objective)
    failures = {f["asset_id"]: f.get("at_hour", 0) for f in initial_failures}

    candidates, rejected, unaffected = _build_candidates(graph, catalog, base_cascade, failures)

    # standalone gain of each candidate; no gain -> rejected
    useful = []
    for c in candidates:
        c["standalone_gain"] = round(ev.score([c]) - base_score, 6)
        if c["standalone_gain"] <= EPS:
            rejected.append({**_brief(c), "reason": "no modelled benefit in this scenario"})
        elif c["standalone_gain"] < min_gain - EPS:
            rejected.append({**_brief(c), "reason": f"below materiality threshold: gain {c['standalone_gain']:g} < "
                             f"min_gain {min_gain:g}", "standalone_gain": c["standalone_gain"]})
        elif c["cost"] > budget + EPS:
            rejected.append({**_brief(c), "reason": f"cost {c['cost']:g} exceeds the budget {budget:g}"})
        elif any(r in limits and v > limits[r] + EPS for r, v in c["resources"].items()):
            rejected.append({**_brief(c), "reason": "needs more of a resource than the stated limit"})
        else:
            useful.append(c)

    useful.sort(key=lambda c: (-(c["standalone_gain"] / c["cost"] if c["cost"] > 0 else math.inf), c["instance_id"]))
    screened = len(useful) > max_candidates
    kept = useful[:max_candidates]
    for c in useful[max_candidates:]:
        rejected.append({**_brief(c), "reason": "screened out: lower standalone gain per cost than the kept "
                         f"{max_candidates} candidates (search covers only the kept ones)",
                         "standalone_gain": c["standalone_gain"]})
    kept.sort(key=lambda c: c["instance_id"])

    best, stats = _search(kept, float(budget), limits, ev, base_score)
    chosen = sorted(best["set"], key=lambda a: a["instance_id"])
    final_cascade, final_survival = ev.run(chosen, with_paths=True)
    final_score = _objective_value(final_survival["usci"]["curve"], horizon, objective)

    selected = []
    for a in chosen:
        without = ev.score([x for x in chosen if x is not a])
        selected.append({
            "action_id": a["action_id"], "name": a["name"], "target": a["target"],
            "target_name": graph.nodes[a["target"]]["name"],
            "target_is_scenario": graph.nodes[a["target"]]["is_scenario"],
            "cost": a["cost"], "resources": a["resources"], "lead_time_h": a["lead_time_h"],
            "effect": a["effect_model"], "assets_reached": a["reaches"], "assets_too_late_for": a["too_late_for"],
            "standalone_gain": a["standalone_gain"], "marginal_gain_in_chosen_set": round(final_score - without, 6),
            "tied_alternatives": sum(1 for u in useful if u is not a and u["action_id"] == a["action_id"]
                                     and abs(u["cost"] - a["cost"]) <= EPS
                                     and abs(u["standalone_gain"] - a["standalone_gain"]) <= 1e-9),
            "evidence_basis": a["evidence_basis"]})
    not_chosen = [c for c in kept if c not in chosen]
    for c in not_chosen:
        rejected.append({**_brief(c), "reason": "not selected: the budget / resource limits are better spent on the "
                         "chosen set", "standalone_gain": c["standalone_gain"]})

    used = {}
    for a in chosen:
        for r, v in a["resources"].items():
            used[r] = used.get(r, 0.0) + v
    warnings = list(final_survival["warnings"])
    if any(s["target_is_scenario"] for s in selected):
        warnings.append("Some selected actions target illustrative scenario assets; their modelled benefit is not "
                        "a real-world benefit. USCI weights strongly drive this ranking.")
    if screened:
        warnings.append(f"{len(useful)} useful candidates were screened to {max_candidates} by standalone gain per "
                        "cost. The search is exact within the kept candidates only.")
    if not chosen:
        warnings.append("No action improves the objective within the budget and resource limits.")

    result = {
        "engine_version": ENGINE_VERSION,
        "kind": "modelled comparison under assumptions; not a forecast",
        "objective": {"name": objective,
                      "definition": {"mean_usci": "time-averaged USCI over the horizon (exact, piecewise constant)",
                                     "final_usci": "USCI at the end of the horizon",
                                     "min_usci": "lowest USCI during the horizon"}[objective]},
        "inputs": {"initial_failures": base_cascade["inputs"]["initial_failures"],
                   "time_steps_h": base_cascade["inputs"]["time_steps_h"], "horizon_h": horizon,
                   "backup_hours_by_type": base_cascade["inputs"]["backup_hours_by_type"],
                   "backup_hours_by_asset": base_cascade["inputs"]["backup_hours_by_asset"],
                   "default_threshold": default_threshold, "service_thresholds": dict(sorted((service_thresholds or {}).items())),
                   "usci_weights": base_survival["usci"]["weights"], "budget": budget,
                   "resource_limits": dict(sorted(limits.items())), "max_candidates": max_candidates, "min_gain": min_gain,
                   "catalog": catalog, "graph_fingerprint": base_cascade["inputs"]["graph_fingerprint"]},
        "method": {
            "search": "exhaustive over all feasible subsets of the kept candidates (each re-simulated with the "
                      "real cascade engine)",
            "optimal_within": "kept candidates" if screened else "all useful candidates",
            "screened_by_heuristic": screened,
            "candidates_generated": len(candidates), "candidates_kept": len(kept),
            "feasible_subsets_evaluated": stats["feasible_subsets_evaluated"],
            "tie_break": "higher objective, then lower cost, then fewer actions, then action id",
            "min_gain": min_gain,
            "min_gain_note": "candidates whose standalone gain is below min_gain are not searched (assumed materiality "
                             "threshold; set min_gain=0 to disable). Spending is not forced: unspent budget is shown.",
            "targets_not_affected_in_baseline_not_considered": unaffected,
            "assumptions": "costs, crews, lead times and effect sizes are assumed placeholders",
        },
        "baseline": _outcome(base_cascade, base_survival, base_score),
        "intervention": _outcome(final_cascade, final_survival, final_score),
        "comparison": _comparison(base_survival, final_survival, base_score, final_score, base_cascade, final_cascade),
        "selected_actions": selected,
        "budget_used": {"cost": round(best["cost"], 6), "budget": budget, "remaining": round(budget - best["cost"], 6),
                        "resources_used": used, "resource_limits": limits},
        "rejected_actions": _trim_rejected(rejected, include_all_rejected),
        "rejected_counts": _count_reasons(rejected),
        "rejected_listing": {"total": len(rejected), "shown": len(_trim_rejected(rejected, include_all_rejected)),
                             "per_reason_limit": None if include_all_rejected else REJECTED_PER_REASON,
                             "note": "rejected_counts always covers every rejected candidate"},
        "warnings": warnings,
        "uncertainty_notes": ["Benefit depends on the assumed effect sizes, the USCI weights and the hypothetical "
                              "outage; it is not a prediction of real-world outcomes.",
                              "Dependency links are proximity-based inferences unless labelled otherwise."],
        "human_review": "Decision support only. A person must review and approve any action.",
    }
    result["run_id"] = "opt_" + hashlib.sha256(json.dumps(
        {"i": result["inputs"], "v": ENGINE_VERSION, "o": objective}, sort_keys=True, default=str).encode()
    ).hexdigest()[:12]
    if save:
        ce.save_run(result, runs_dir)
    return result


def _outcome(cascade, survival, score):
    return {"objective_value": round(score, 6),
            "usci": survival["usci"],
            "services": {s: {"availability_by_step": v["availability_by_step"],
                             "minimum_availability": v["minimum_availability"],
                             "survival_time_h": v["survival_time_h"], "survival_status": v["survival_status"]}
                         for s, v in survival["services"].items()},
            "summary": cascade["summary"], "protected_supply": cascade["inputs"]["protected_supply"]}


def _comparison(b, i, bs, fs, bc, fc):
    per = {}
    for s in b["services"]:
        bt, it = b["services"][s]["survival_time_h"], i["services"][s]["survival_time_h"]
        per[s] = {"minimum_availability": {"baseline": b["services"][s]["minimum_availability"],
                                           "intervention": i["services"][s]["minimum_availability"],
                                           "delta": round(i["services"][s]["minimum_availability"]
                                                          - b["services"][s]["minimum_availability"], 6)},
                  "survival_time_h": {"baseline": bt, "intervention": it},
                  "survival_status": {"baseline": b["services"][s]["survival_status"],
                                      "intervention": i["services"][s]["survival_status"]}}
    return {"objective_delta": round(fs - bs, 6),
            "usci_minimum": {"baseline": b["usci"]["minimum"], "intervention": i["usci"]["minimum"],
                             "delta": round(i["usci"]["minimum"] - b["usci"]["minimum"], 6)},
            "per_service": per,
            "same_scenario_and_rules": all(bc["inputs"][k] == fc["inputs"][k] for k in (
                "initial_failures", "time_steps_h", "backup_hours_by_type", "graph_fingerprint"))
            and bc["model_rules"] == fc["model_rules"] and b["usci"]["weights"] == i["usci"]["weights"]
            and all(b["services"][s]["threshold"] == i["services"][s]["threshold"] for s in b["services"])}


def _count_reasons(rejected):
    counts = {}
    for r in rejected:
        key = r["reason"].split(":")[0]
        counts[key] = counts.get(key, 0) + 1
    return counts


def _trim_rejected(rejected, include_all=False, per_reason=REJECTED_PER_REASON):
    """Keep the listing readable: at most `per_reason` rows per rejection reason (highest standalone gain first),
    in original order. Counts in `rejected_counts` are never trimmed."""
    if include_all:
        return list(rejected)
    by_reason = {}
    for idx, r in enumerate(rejected):
        by_reason.setdefault(r["reason"].split(":")[0], []).append((idx, r))
    keep = set()
    for rows in by_reason.values():
        rows = sorted(rows, key=lambda x: (-x[1].get("standalone_gain", 0.0), x[1]["target"], x[1]["action_id"]))
        keep.update(i for i, _ in rows[:per_reason])
    return [r for i, r in enumerate(rejected) if i in keep]
