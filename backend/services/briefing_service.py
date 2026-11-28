"""
ResilMap 2.0 - Step 7: evidence-grounded briefing from a saved optimizer run.

The briefing is TEMPLATE-DRIVEN and deterministic. It never computes the model itself: every number in the text
comes from a field of the saved run (or from a small, named derived calculation) and carries an evidence ID.

Grounding rules enforced by `validate_briefing` (a briefing that fails is never returned by the API):
  1. Every statement cites evidence IDs that exist in the evidence table.
  2. Every evidence entry is re-read from the run and re-formatted; it must equal what was stored.
  3. Every numeric token in a statement must be the rendered value of an evidence entry cited by THAT statement.
  4. "Verbatim" statements (warnings, uncertainty notes, human-review line) must equal the run field exactly.
  5. No banned claim wording (guarantees, accuracy percentages, "globally optimal", ...).

An optional `rewriter(text) -> text` hook can polish the wording of non-verbatim statements (for example with an LLM).
Each rewritten statement is re-validated alone and silently reverted to the template text if it fails, so a language
model can change phrasing but cannot introduce a number or a banned claim.

Pure Python; no web framework; no network.
"""
import hashlib
import re

BRIEFING_VERSION = "briefing-v2"   # v2: gains below 0.001 print as "under 0.001", not "0.000"
BANNED_PATTERNS = [
    r"guarante", r"\b\d+(\.\d+)?\s*%\s*accura", r"\baccuracy\b", r"globally optimal", r"world'?s first",
    r"\bfirst[- ]ever\b", r"\bunique\b", r"\bwill (fail|survive|collapse)\b", r"real-time status",
]
NUMBER = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?(?![\w])")


class BriefingInputError(ValueError):
    """The run cannot be briefed (not an optimizer result, or malformed)."""


# ---------------------------------------------------------------- path resolution + derived values
def _get(run, path):
    cur = run
    for part in re.findall(r"[^.\[\]]+", path):
        if isinstance(cur, list):
            cur = cur[int(part)]
        else:
            cur = cur[part]
    return cur


def _derived_scenario_share(run):
    """Percent of the selected actions' marginal gain that comes from illustrative scenario assets."""
    sel = run["selected_actions"]
    total = sum(a["marginal_gain_in_chosen_set"] for a in sel)
    if total <= 0:
        return None
    return 100.0 * sum(a["marginal_gain_in_chosen_set"] for a in sel if a["target_is_scenario"]) / total


DERIVED = {"derived:scenario_gain_share_pct": _derived_scenario_share}


def _resolve(run, path):
    return DERIVED[path](run) if path in DERIVED else _get(run, path)


GAIN_FMT = "gain:{:.3f}"   # three decimals, but a non-zero gain smaller than 0.001 never prints as "0.000"
GAIN_FLOOR = 0.001


def _render(value, fmt, none_text):
    if value is None:
        return none_text
    if fmt == GAIN_FMT:
        v = float(value)
        if 0 < v < GAIN_FLOOR:
            return "under 0.001"
        if -GAIN_FLOOR < v < 0:
            return "under 0.001 (negative)"
        return "{:.3f}".format(0.0 if v == 0 else v)      # no "-0.000"
    return fmt.format(value)


# ---------------------------------------------------------------- building blocks
class _Ctx:
    """Collects evidence while statements are composed."""

    def __init__(self, run):
        self.run = run
        self.evidence = []            # ordered
        self._by_key = {}
        self.statements = []
        self._used = None

    def val(self, path, fmt="{:g}", none_text="none"):
        """Return the rendered value of a run field and register it as evidence for the current statement."""
        value = _resolve(self.run, path)
        rendered = _render(value, fmt, none_text)
        key = (path, fmt, none_text)
        if key not in self._by_key:
            eid = f"E{len(self.evidence) + 1}"
            self._by_key[key] = eid
            self.evidence.append({"id": eid, "path": path, "fmt": fmt, "none_text": none_text,
                                  "value": value, "rendered": rendered})
        self._used.append(self._by_key[key])
        return rendered

    def text(self, path):
        return self.val(path, "{}")

    def add(self, section, build, verbatim_of=None):
        self._used = []
        text = build()
        ids = []
        for i in self._used:
            if i not in ids:
                ids.append(i)
        self.statements.append({"id": f"S{len(self.statements) + 1}", "section": section, "text": text,
                                "evidence": ids, "verbatim_of": verbatim_of})


def _hours(x):
    return f"{x} h"


# ---------------------------------------------------------------- composition
def _compose(run):
    c = _Ctx(run)
    svc = sorted(run["baseline"]["services"])
    sel = run["selected_actions"]
    inp = run["inputs"]

    # ---- headline
    c.add("Headline", lambda: (
        f"Under the stated assumptions, the {'recommended portfolio' if sel else 'best feasible choice (no action)'} "
        f"{'raises' if run['comparison']['objective_delta'] > 0 else 'changes'} the time-averaged USCI from {c.val('baseline.objective_value', '{:.3f}')} to "
        f"{c.val('intervention.objective_value', '{:.3f}')}. This is a modelled what-if comparison, not a forecast."
        if run["objective"]["name"] == "mean_usci" else
        f"Under the stated assumptions, the objective ({c.text('objective.name')}) changes from "
        f"{c.val('baseline.objective_value', '{:.3f}')} to {c.val('intervention.objective_value', '{:.3f}')}. "
        "This is a modelled what-if comparison, not a forecast."))

    # ---- scenario
    def scenario():
        parts = []
        for i in range(len(inp["initial_failures"])):
            parts.append(f"{c.text(f'inputs.initial_failures[{i}].asset_id')} at hour "
                         f"{c.val(f'inputs.initial_failures[{i}].at_hour')}")
        return ("Hypothetical outage (assumed, not predicted from hazard data): " + "; ".join(parts)
                + f". Horizon: {c.val('inputs.horizon_h')} hours.")
    c.add("Scenario", scenario)
    c.add("Scenario", lambda: f"Objective: {c.text('objective.name')}, defined as {c.text('objective.definition')}.")

    # ---- baseline
    def base_summary():
        first = run["baseline"]["summary"]["first_cascade_failure_h"]
        tail = (f"the first cascade failure comes at hour {c.val('baseline.summary.first_cascade_failure_h')}"
                if first is not None else "no cascade failure beyond the initial outage occurs within the horizon")
        return (f"Without action, {c.val('baseline.summary.assets_affected')} assets are affected within the "
                f"horizon and {tail}.")
    c.add("Without action", base_summary)
    for s in svc:
        def line(s=s):
            thr = (f"inputs.service_thresholds.{s}" if s in inp.get("service_thresholds", {})
                   else "inputs.default_threshold")
            t = run["baseline"]["services"][s]["survival_time_h"]
            if t is None:
                return (f"Service {s}: availability does not fall below its threshold {c.val(thr)} within the horizon "
                        f"(minimum availability {c.val(f'baseline.services.{s}.minimum_availability', '{:.3f}')}).")
            return (f"Service {s}: availability falls below the threshold {c.val(thr)} at hour "
                    f"{c.val(f'baseline.services.{s}.survival_time_h')} "
                    f"(minimum availability {c.val(f'baseline.services.{s}.minimum_availability', '{:.3f}')}).")
        c.add("Without action", line)
    c.add("Without action", lambda: (
        f"Minimum USCI without action: {c.val('baseline.usci.minimum', '{:.3f}')}. "
        "Read it together with the per-service values above."))

    # ---- recommendation
    if not sel:
        c.add("Recommended actions", lambda: (
            "No action improves the objective within the budget and resource limits "
            f"(budget {c.val('budget_used.budget')} cost units)."))
    for i, a in enumerate(sel):
        def act(i=i, a=a):
            res = ", ".join(f"{k} {c.val(f'selected_actions[{i}].resources.{k}')}" for k in sorted(a["resources"]))
            tag = " This target is an illustrative scenario asset." if a["target_is_scenario"] else ""
            return (f"{c.text(f'selected_actions[{i}].action_id')} at {c.text(f'selected_actions[{i}].target')} "
                    f"({c.text(f'selected_actions[{i}].target_name')}): cost {c.val(f'selected_actions[{i}].cost')}, "
                    f"resources: {res}, lead time {c.val(f'selected_actions[{i}].lead_time_h')} h; modelled gain in the "
                    f"objective {c.val(f'selected_actions[{i}].marginal_gain_in_chosen_set', GAIN_FMT)}.{tag}")
        c.add("Recommended actions", act)

    def budget():
        used = run["budget_used"]
        res = ", ".join(
            f"{k} {c.val(f'budget_used.resources_used.{k}')}"
            + (f" of {c.val(f'budget_used.resource_limits.{k}')}" if k in used["resource_limits"] else "")
            for k in sorted(used["resources_used"]))
        return (f"Budget used: {c.val('budget_used.cost')} of {c.val('budget_used.budget')} cost units "
                f"({c.val('budget_used.remaining')} unspent)" + (f"; resources used: {res}." if res else "."))
    c.add("Recommended actions", budget)
    if "min_gain" in run["method"]:
        c.add("Recommended actions", lambda: (
            f"Candidates whose standalone gain is below {c.val('method.min_gain')} were not funded: "
            "the budget is not spent for its own sake."))

    # ---- outcome
    def outcome():
        d = run["comparison"]["objective_delta"]
        word = "improvement" if d >= 0 else "change"
        return (f"{c.text('objective.name')}: {c.val('baseline.objective_value', '{:.3f}')} to "
                f"{c.val('intervention.objective_value', '{:.3f}')} ({word} of "
                f"{c.val('comparison.objective_delta', GAIN_FMT)}). Minimum USCI: "
                f"{c.val('comparison.usci_minimum.baseline', '{:.3f}')} to "
                f"{c.val('comparison.usci_minimum.intervention', '{:.3f}')}.")
    c.add("Outcome: baseline vs intervention", outcome)
    delayed = []
    for s in svc:
        def line(s=s):
            b = run["comparison"]["per_service"][s]["survival_time_h"]["baseline"]
            i = run["comparison"]["per_service"][s]["survival_time_h"]["intervention"]
            mins = (f"minimum availability {c.val(f'comparison.per_service.{s}.minimum_availability.baseline', '{:.3f}')}"
                    f" to {c.val(f'comparison.per_service.{s}.minimum_availability.intervention', '{:.3f}')}")
            bp, ip = f"comparison.per_service.{s}.survival_time_h.baseline", f"comparison.per_service.{s}.survival_time_h.intervention"
            if b is None and i is None:
                return f"Service {s}: no threshold crossing within the horizon in either case; {mins}."
            if b is not None and i is None:
                return f"Service {s}: threshold crossing at hour {c.val(bp)} without action; none within the horizon with the actions; {mins}."
            if b is None:
                return f"Service {s}: no crossing without action, but crossing at hour {c.val(ip)} with the actions; {mins}."
            if b == i:
                return f"Service {s}: threshold crossing stays at hour {c.val(bp)} (the actions do not change it); {mins}."
            return f"Service {s}: threshold crossing moves from hour {c.val(bp)} to hour {c.val(ip)}; {mins}."
        c.add("Outcome: baseline vs intervention", line)
        ps = run["comparison"]["per_service"][s]["survival_time_h"]
        if ps["baseline"] is not None and ps["intervention"] is not None and ps["intervention"] > ps["baseline"]:
            delayed.append(s)
    if delayed:
        def delay_line():
            for s_ in delayed:                       # cite the two crossing times this statement rests on
                c.val(f"comparison.per_service.{s_}.survival_time_h.baseline")
                c.val(f"comparison.per_service.{s_}.survival_time_h.intervention")
            return ("For " + " and ".join(delayed) + ", the actions delay the threshold crossing but do not "
                    "prevent it within the horizon.")
        c.add("Outcome: baseline vs intervention", delay_line)
    if any(a["target_is_scenario"] for a in sel):
        share = _derived_scenario_share(run)
        if share is not None:
            c.add("Outcome: baseline vs intervention", lambda: (
                f"About {c.val('derived:scenario_gain_share_pct', '{:.0f}')}% of the modelled gain comes from "
                "illustrative scenario assets, so it is not a real-world benefit."))

    # ---- assumptions and evidence
    def weights():
        w = run["baseline"]["usci"]["weights"]
        return (f"USCI weights ({c.text('baseline.usci.weights_basis')}): "
                + ", ".join(f"{k} {c.val(f'baseline.usci.weights.{k}')}" for k in sorted(w)) + ".")
    c.add("Assumptions and evidence", weights)
    c.add("Assumptions and evidence", lambda: (
        "Backup durations assumed by asset type: " + ", ".join(
            f"{k} {c.val(f'inputs.backup_hours_by_type.{k}')} h" for k in sorted(inp["backup_hours_by_type"])) + "."))
    c.add("Assumptions and evidence", lambda: c.text("method.assumptions").capitalize() + ".")
    if run["baseline"]["summary"]["uses_inferred_links"]:
        c.add("Assumptions and evidence", lambda: (
            c.val("baseline.summary.uses_inferred_links", "{}") and
            "Some dependency links used are inferred from proximity; they are not confirmed connections."))
    if run["baseline"]["summary"]["uses_scenario_links"]:
        c.add("Assumptions and evidence", lambda: (
            c.val("baseline.summary.uses_scenario_links", "{}") and
            "Some dependency links used are scenario-defined and illustrative."))
    c.add("Assumptions and evidence", lambda: (
        f"Search: {c.val('method.candidates_kept')} of {c.val('method.candidates_generated')} candidate actions "
        f"were searched ({c.val('method.feasible_subsets_evaluated')} feasible combinations). The search is exact "
        f"over: {c.text('method.optimal_within')}."))
    for i, _ in enumerate(run["warnings"]):
        c.add("Assumptions and evidence", lambda i=i: c.text(f"warnings[{i}]"), verbatim_of=f"warnings[{i}]")

    # ---- uncertainty
    for i, _ in enumerate(run["uncertainty_notes"]):
        c.add("Uncertainty", lambda i=i: c.text(f"uncertainty_notes[{i}]"), verbatim_of=f"uncertainty_notes[{i}]")
    c.add("Uncertainty", lambda: ("Only one set of assumptions was evaluated; no low/base/high sensitivity is "
                                  "included here, and no confidence percentage is given because there is no "
                                  "statistical basis for one."))

    # ---- approval
    c.add("Human approval", lambda: c.text("human_review"), verbatim_of="human_review")
    return c


# ---------------------------------------------------------------- validation
def _numbers_in(text, masks):
    for m in sorted((m for m in masks if m), key=len, reverse=True):
        text = text.replace(m, " ")
    return NUMBER.findall(text)


def validate_briefing(briefing, run):
    errors = []
    ev = {e["id"]: e for e in briefing["evidence"]}
    # 2. evidence re-read from the run
    for e in briefing["evidence"]:
        try:
            now = _render(_resolve(run, e["path"]), e["fmt"], e["none_text"])
        except Exception as exc:                                   # noqa: BLE001
            errors.append(f"{e['id']}: path {e['path']!r} cannot be resolved ({exc!r})")
            continue
        if now != e["rendered"]:
            errors.append(f"{e['id']}: stored {e['rendered']!r} but the run says {now!r} at {e['path']}")
    tokens_checked = 0
    for st in briefing["statements"]:
        cited = [ev.get(i) for i in st["evidence"]]
        if any(x is None for x in cited):
            errors.append(f"{st['id']}: cites an unknown evidence id")
            continue
        # 4. verbatim
        if st.get("verbatim_of"):
            try:
                if st["text"] != _get(run, st["verbatim_of"]):
                    errors.append(f"{st['id']}: not identical to run field {st['verbatim_of']}")
            except Exception:                                      # noqa: BLE001
                errors.append(f"{st['id']}: run field {st['verbatim_of']} not found")
        # 3. numeric tokens must be rendered values of cited evidence
        allowed = [e["rendered"] for e in cited if NUMBER.fullmatch(str(e["rendered"]))]
        masks = [e["rendered"] for e in cited if not NUMBER.fullmatch(str(e["rendered"]))]
        for tok in _numbers_in(st["text"], masks):
            tokens_checked += 1
            if tok in allowed:
                allowed.remove(tok)
            elif tok not in [e["rendered"] for e in cited]:
                errors.append(f"{st['id']}: number {tok} is not backed by cited evidence")
        # 5. banned claims
        for pat in BANNED_PATTERNS:
            if re.search(pat, st["text"], re.I):
                errors.append(f"{st['id']}: banned claim wording ({pat})")
    return {"ok": not errors, "errors": errors, "statements_checked": len(briefing["statements"]),
            "numeric_tokens_checked": tokens_checked, "evidence_checked": len(briefing["evidence"])}


# ---------------------------------------------------------------- public entry point
def _markdown(briefing):
    lines = [f"# Resilience briefing - run {briefing['run_id']}", ""]
    section = None
    for st in briefing["statements"]:
        if st["section"] != section:
            section = st["section"]
            lines += ["", f"## {section}"]
        ids = ",".join(st["evidence"])
        lines.append(f"- {st['text']}" + (f" [{ids}]" if ids else ""))
    return "\n".join(lines) + "\n"


def generate_briefing(run, rewriter=None):
    if not isinstance(run, dict) or "selected_actions" not in run or "comparison" not in run:
        raise BriefingInputError("Briefings are generated from a saved optimizer run (run_id starting 'opt_').")
    c = _compose(run)
    sections = []
    for st in c.statements:
        if not sections or sections[-1]["title"] != st["section"]:
            sections.append({"title": st["section"], "statement_ids": []})
        sections[-1]["statement_ids"].append(st["id"])
    briefing = {
        "briefing_version": BRIEFING_VERSION,
        "run_id": run.get("run_id"),
        "briefing_id": "brief_" + hashlib.sha256(f"{run.get('run_id')}|{BRIEFING_VERSION}".encode()).hexdigest()[:12],
        "kind": "evidence-grounded summary of a modelled what-if run; not a forecast",
        "generated_by": "template" + (" + rewriter (statements re-validated, reverted on failure)" if rewriter else ""),
        "sections": sections,
        "statements": c.statements,
        "evidence": c.evidence,
        "human_review": run["human_review"],
    }
    if rewriter:
        reverted = []
        for st in briefing["statements"]:
            if st.get("verbatim_of"):
                continue
            original = st["text"]
            try:
                candidate = rewriter(original)
            except Exception:                                      # noqa: BLE001
                candidate = None
            if not isinstance(candidate, str) or not candidate.strip():
                reverted.append(st["id"])
                continue
            st["text"] = candidate
            if not validate_briefing({**briefing, "statements": [st]}, run)["ok"]:
                st["text"] = original
                reverted.append(st["id"])
        briefing["rewriter_reverted"] = reverted
    briefing["markdown"] = _markdown(briefing)
    briefing["validation"] = validate_briefing(briefing, run)
    return briefing
