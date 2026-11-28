"""
ResilMap 2.0 - Step 8: claims guard.

Scans any output (a string, or a nested dict/list such as an API response) for wording the blueprint says we
must NOT claim without evidence (section 12):
    exact real-world failure prediction, accuracy percentages, verified real-time status of all infrastructure,
    guaranteed survival, "globally first/unique", "globally optimal" for a heuristic.

Disclaimers are allowed: a match preceded closely by a negation ("not a probability", "not predicted from hazard
data", "no confidence percentage") is not a violation.

Also flags JSON FIELD NAMES that imply such a claim (e.g. "failure_probability", "accuracy").

Pure Python; no web framework; no network.
"""
import re

# (rule name, pattern) - case-insensitive
BANNED_TEXT = [
    ("guarantee", r"guarant"),
    ("accuracy_claim", r"\baccura(?:cy|te)\b"),
    ("percent_confidence", r"\b\d+(?:\.\d+)?\s*%\s*(?:accura|confiden|certain|sure|reliab)"),
    ("probability", r"\bprobabilit(?:y|ies)\b|\blikelihood of failure\b|\bchance of failure\b"),
    ("prediction", r"\bpredict(?:s|ed|ion|ions|ive)?\b"),
    ("will_fail_or_survive", r"\bwill (?:definitely |certainly )?(?:fail|survive|collapse|go down)\b"),
    ("globally_optimal", r"\bglobally optimal\b|\bthe optimal solution\b|\bproven optimal\b"),
    ("novelty", r"\bworld'?s first\b|\bfirst[- ]ever\b|\bglobally first\b|\bfirst of its kind\b"),
    ("unique", r"\bunique(?:ly)?\b"),
    ("real_time_status", r"\breal[- ]time status\b|\blive status of all\b|\bverified real[- ]time\b"),
]
BANNED_KEYS = [
    ("probability_field", r"probabilit|likelihood"),
    ("accuracy_field", r"accura"),
    ("guarantee_field", r"guarant"),
    ("prediction_field", r"predict"),
]
NEGATION = re.compile(r"\b(?:not|no|never|without|nor|cannot|can't|isn't|aren't|doesn't|don't|neither)\b[^.;:!?]{0,40}$",
                      re.I)

# Values under these keys are source DATA (facility names), not our claims; a hospital may be called "Unique ...".
DATA_KEYS = {"name", "target_name", "asset_name", "hospital", "substation", "Asset_Name", "source"}

_COMPILED_TEXT = [(n, re.compile(p, re.I)) for n, p in BANNED_TEXT]
_COMPILED_KEYS = [(n, re.compile(p, re.I)) for n, p in BANNED_KEYS]


def scan_text(text, where="text"):
    """Return a list of violations in one string: {where, rule, match, context}."""
    out = []
    if not isinstance(text, str):
        return out
    for rule, rx in _COMPILED_TEXT:
        for m in rx.finditer(text):
            before = text[max(0, m.start() - 60):m.start()]
            if NEGATION.search(before):
                continue
            out.append({"where": where, "rule": rule, "match": m.group(0),
                        "context": text[max(0, m.start() - 40):m.end() + 40]})
    return out


def scan(obj, where="$"):
    """Recursively scan strings and dict keys of any JSON-like object."""
    out = []
    if isinstance(obj, str):
        return scan_text(obj, where)
    if isinstance(obj, dict):
        for k, v in obj.items():
            path = f"{where}.{k}"
            if isinstance(k, str):
                for rule, rx in _COMPILED_KEYS:
                    if rx.search(k):
                        out.append({"where": path, "rule": rule, "match": k, "context": "field name"})
            if k in DATA_KEYS:
                continue
            out.extend(scan(v, path))
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            out.extend(scan(v, f"{where}[{i}]"))
    return out


def assert_clean(obj, label="output"):
    """Raise AssertionError listing every violation (used by tests and the rehearsal script)."""
    found = scan(obj)
    if found:
        lines = [f"  {v['where']}: [{v['rule']}] '{v['match']}' ... {v['context']!r}" for v in found[:20]]
        raise AssertionError(f"{label}: {len(found)} unsupported-claim wording(s):\n" + "\n".join(lines))
    return True
