"""
ResilMap 2.0 - Step 5: service availability, survival time and USCI.

Builds on the Step 4 cascade result (no second model):
  * SERVICE = a sector (healthcare, energy, ...). Its availability is the criticality-weighted mean
    of its assets' availability:  A_s(t) = sum(c_i * A_i(t)) / sum(c_i)
    over the MODELLED assets of that sector, i.e. assets that appear in at least one dependency
    edge. Assets with no modelled dependency are left out, not counted as 'fine'.
  * SURVIVAL TIME (blueprint 6C):  T_s = min{ t : A_s(t) < theta_s }.  Availability only changes at
    event times, so the crossing time is exact, not rounded to a grid. If it never crosses within
    the horizon the result says so explicitly.
  * USCI(t) = sum(w_s * A_s(t)), weights sum to 1, shown next to every per-service value.
  * Optional sensitivity: backup durations x0.5 / x1 / x1.5. This is a what-if on ONE assumption,
    not a statistical confidence interval.

Weights, thresholds and backup hours are declared assumptions (labelled 'assumed' in the output).
Deterministic; pure Python.
"""
import math

from services import cascade_engine as ce

DEFAULT_THRESHOLD = 0.5
SENSITIVITY_FACTORS = {"low": 0.5, "base": 1.0, "high": 1.5}   # low = shorter backup = worse case
NOT_CROSSED = "threshold not crossed within horizon"
EPS = 1e-9


class ServiceModelError(ValueError):
    """Service-model parameters are invalid; nothing is computed."""


# ---------------------------------------------------------------- availability reconstruction
def _asset_availability(record, t):
    """Availability of one affected asset at hour t (right-continuous step function)."""
    a = 1.0
    if record["initial_failure"] and record["initial_failure_at_h"] <= t + EPS:
        a = 0.0
    for c in record["causes"]:
        if c["takes_effect_at_h"] <= t + EPS:
            a = min(a, c["availability_after"])
    return a


def _scope(graph):
    """sector -> list of (asset_id, criticality) over assets that appear in at least one edge."""
    connected = {e["from_asset_id"] for e in graph.edges} | {e["to_asset_id"] for e in graph.edges}
    scope = {}
    for aid in sorted(connected):
        node = graph.nodes[aid]
        crit = node.get("criticality")
        crit = float(crit) if crit is not None and not (isinstance(crit, float) and math.isnan(crit)) else 1.0
        if crit <= 0:
            crit = 1.0
        scope.setdefault(node["sector"], []).append((aid, crit))
    return scope


def _resolve_weights(sectors, weights):
    if weights is None:
        w = 1.0 / len(sectors)
        return {s: w for s in sectors}, "assumed: equal weights across the modelled sectors"
    if set(weights) != set(sectors):
        raise ServiceModelError(f"usci_weights must name exactly the modelled sectors {sorted(sectors)}; "
                                f"got {sorted(weights)}.")
    if any((not isinstance(v, (int, float))) or v < 0 for v in weights.values()):
        raise ServiceModelError("usci_weights must be numbers >= 0.")
    if abs(sum(weights.values()) - 1.0) > 1e-6:
        raise ServiceModelError(f"usci_weights must sum to 1 (they sum to {sum(weights.values()):.6f}).")
    return {s: float(weights[s]) for s in sectors}, "assumed: supplied by the user"


def _resolve_thresholds(sectors, default_threshold, service_thresholds):
    def check(label, v):
        if not isinstance(v, (int, float)) or not (0 < v <= 1):
            raise ServiceModelError(f"{label} must be a number in (0, 1].")
    check("default_threshold", default_threshold)
    out = {s: float(default_threshold) for s in sectors}
    for s, v in (service_thresholds or {}).items():
        if s not in out:
            raise ServiceModelError(f"service_thresholds names '{s}', which is not a modelled sector "
                                    f"({sorted(sectors)}).")
        check(f"service_thresholds['{s}']", v)
        out[s] = float(v)
    return out


# ---------------------------------------------------------------- core
def compute_service_survival(graph, cascade, default_threshold=DEFAULT_THRESHOLD,
                             service_thresholds=None, usci_weights=None):
    scope = _scope(graph)
    if not scope:
        raise ServiceModelError("The graph has no dependency edges, so no service can be modelled.")
    sectors = sorted(scope)
    weights, weights_basis = _resolve_weights(sectors, usci_weights)
    thetas = _resolve_thresholds(sectors, default_threshold, service_thresholds)
    records = {a["asset_id"]: a for a in cascade["affected_assets"]}
    steps, horizon = cascade["inputs"]["time_steps_h"], cascade["inputs"]["horizon_h"]

    # exact change points: availability only changes when an event takes effect
    points = {0.0, *steps}
    for a in cascade["affected_assets"]:
        if a["initial_failure"] and a["initial_failure_at_h"] <= horizon:
            points.add(float(a["initial_failure_at_h"]))
        points.update(float(c["takes_effect_at_h"]) for c in a["causes"] if c["takes_effect_at_h"] <= horizon)
    points = sorted(p for p in points if p <= horizon)

    def service_avail(sector, t):
        total = sum(c for _, c in scope[sector])
        return sum(c * (_asset_availability(records[aid], t) if aid in records else 1.0)
                   for aid, c in scope[sector]) / total

    services, warnings = {}, []
    for s in sectors:
        curve = [{"hour": t, "availability": round(service_avail(s, t), 6)} for t in points]
        crossing = next((c["hour"] for c in curve if c["availability"] < thetas[s] - EPS), None)
        members = scope[s]
        scenario_only = all(graph.nodes[aid]["is_scenario"] for aid, _ in members)
        if scenario_only:
            warnings.append(f"Service '{s}' is defined only by illustrative scenario assets, not real data.")
        services[s] = {
            "n_assets_modelled": len(members), "n_assets_affected": sum(1 for aid, _ in members if aid in records),
            "threshold": thetas[s], "threshold_basis": "assumed",
            "availability_curve": curve,
            "availability_by_step": {ce._key(t): round(service_avail(s, t), 6) for t in steps},
            "minimum_availability": min(c["availability"] for c in curve),
            "survival_time_h": crossing,
            "survival_status": "crossed" if crossing is not None else NOT_CROSSED,
            "is_scenario_only": scenario_only,
        }

    usci_curve = [{"hour": t, "usci": round(sum(weights[s] * service_avail(s, t) for s in sectors), 6),
                   "per_service": {s: round(service_avail(s, t), 6) for s in sectors}} for t in points]
    excluded = sorted({n["sector"] for n in graph.nodes.values()} - set(sectors))
    if excluded:
        warnings.append(f"Sectors with no modelled dependencies are excluded from USCI: {excluded}.")
    warnings.append("Assets with no dependency edges are not part of any service curve; their status is unknown.")

    return {
        "model": {
            "service_availability": "A_s(t) = sum(criticality_i * A_i(t)) / sum(criticality_i) over modelled assets of the sector",
            "survival_time": "T_s = min{t : A_s(t) < theta_s}; exact event time, not a grid value",
            "usci": "USCI(t) = sum(w_s * A_s(t)); weights sum to 1",
            "scope": "assets that appear in at least one dependency edge",
            "provenance": "assumed",
        },
        "services": services,
        "usci": {"weights": weights, "weights_basis": weights_basis,
                 "curve": usci_curve, "by_step": {ce._key(t): next(c["usci"] for c in usci_curve if c["hour"] == t)
                                                  for t in steps},
                 "minimum": min(c["usci"] for c in usci_curve),
                 "note": "Aggregate only; read it together with the per-service values."},
        "warnings": warnings,
    }


def _scaled_backup(factor, by_type, by_asset):
    table = {**ce.BACKUP_HOURS_BY_TYPE, **(by_type or {})}
    return ({k: v * factor for k, v in table.items()},
            {k: v * factor for k, v in (by_asset or {}).items()} or None)


def sensitivity(graph, failures, time_steps, by_type, by_asset, default_threshold, service_thresholds, weights):
    out = {"varies": "backup durations only (x0.5 / x1 / x1.5)",
           "note": "A what-if on one assumption; not a statistical confidence interval.", "cases": {}}
    for name, factor in SENSITIVITY_FACTORS.items():
        bt, ba = _scaled_backup(factor, by_type, by_asset)
        run = ce.run_cascade(graph, failures, time_steps, bt, ba)
        svc = compute_service_survival(graph, run, default_threshold, service_thresholds, weights)
        out["cases"][name] = {"backup_factor": factor, "usci_minimum": svc["usci"]["minimum"],
                              "survival_time_h": {s: v["survival_time_h"] for s, v in svc["services"].items()}}
    return out


def run_full(graph, initial_failures, time_steps=None, backup_hours_by_type=None, backup_hours_by_asset=None,
             default_threshold=DEFAULT_THRESHOLD, service_thresholds=None, usci_weights=None,
             with_sensitivity=False, save=True, runs_dir=ce.RUNS_DIR):
    """Cascade + service survival + USCI (+ optional sensitivity), saved and reproducible by run_id."""
    cascade = ce.run_cascade(graph, initial_failures, time_steps, backup_hours_by_type, backup_hours_by_asset)
    survival = compute_service_survival(graph, cascade, default_threshold, service_thresholds, usci_weights)
    cascade["inputs"]["service_model"] = {
        "default_threshold": default_threshold, "service_thresholds": dict(sorted((service_thresholds or {}).items())),
        "usci_weights": survival["usci"]["weights"], "sensitivity": bool(with_sensitivity)}
    cascade["service_survival"] = survival
    if with_sensitivity:
        cascade["sensitivity"] = sensitivity(
            graph, initial_failures, time_steps, backup_hours_by_type, backup_hours_by_asset,
            default_threshold, service_thresholds, usci_weights)
    cascade["run_id"] = ce.run_id_for(cascade)
    if save:
        ce.save_run(cascade, runs_dir)
    return cascade
