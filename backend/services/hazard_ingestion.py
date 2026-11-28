"""
ResilMap 2.0 - Step 2: hazard ingestion.

One function, get_current_hazards(), always returns the SAME schema, whichever path
produced the data:

    live_api          fresh call to a weather provider succeeded
    cache_fresh       last good reading, younger than the TTL (no new call)
    cache_stale       provider calls failed; last good reading shown, marked stale
    fallback_fixture  provider calls failed and nothing cached; saved fixture shown
    unavailable       everything failed and no usable fixture exists

Honesty rules:
  * data_kind says what the numbers ARE: 'modelled' (Open-Meteo "current" is model
    output, not a ground sensor), 'forecast' (MET Norway), 'observation' (reserved
    for real sensor feeds), or 'sample' (hand-written fixture).
  * retrieval.status says HOW we got them. Fallback paths set is_fallback=true and a banner.
  * Missing values stay missing (None). They are never replaced by 0.
  * Severity is a relative 0-100 index from the existing hazard_scoring functions.

Only the standard library plus risk_engine.hazard_scoring is needed (no web framework),
so this module is easy to unit-test offline.
"""
import json
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.request import Request, urlopen

from risk_engine.hazard_scoring import heat_severity, rainfall_severity

SCHEMA_VERSION = "1.0"
LOCATION = {"name": "Mumbai, Maharashtra", "latitude": 19.0760, "longitude": 72.8777}
CACHE_TTL_SECONDS = 300
NORMAL_RAINFALL_MM = 10.0  # ASSUMPTION carried over from the existing code; not validated

PROJECT_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_PATH = PROJECT_ROOT / "data" / "fixtures" / "hazards_fallback.json"

IST = timezone(timedelta(hours=5, minutes=30))
_FETCH_ERRORS = (OSError, ValueError, KeyError, TypeError, IndexError)  # URLError/HTTPError are OSError

DATA_KINDS = {"observation", "forecast", "modelled", "sample"}
DATA_NOTES = {
    "modelled": "Modelled conditions from a weather model, not ground-sensor readings.",
    "forecast": "Forecast values, not observations.",
    "observation": "Observed values.",
    "sample": "Sample values for development; not real conditions.",
}


# ----------------------------------------------------------------- provider adapters
def _local_to_iso(local_time: str) -> str:
    """'2026-11-28T10:00' (Asia/Kolkata) -> '2026-11-28T10:00:00+05:30'."""
    if len(local_time) == 16:
        local_time += ":00"
    return local_time + "+05:30"


def parse_open_meteo(data: dict) -> dict:
    cur = data["current"]
    observed = _local_to_iso(cur["time"])
    return {
        "provider": "Open-Meteo", "data_kind": "modelled",
        "observed_at": observed, "valid_from": observed, "valid_to": None,
        "temperature_c": cur.get("temperature_2m"),
        "humidity_percent": cur.get("relative_humidity_2m"),
        "precipitation_mm": cur.get("precipitation"),
        "wind_speed_kmh": cur.get("wind_speed_10m"),
        "weather_code": cur.get("weather_code"),
        "precipitation_basis": "model-derived amount over the preceding hour",
    }


def parse_met_norway(data: dict) -> dict:
    entry = data["properties"]["timeseries"][0]
    details = entry["data"]["instant"]["details"]
    next_hour = entry["data"].get("next_1_hours", {}).get("details", {})
    start = datetime.fromisoformat(entry["time"].replace("Z", "+00:00"))
    wind_ms = details.get("wind_speed")
    return {
        "provider": "MET Norway (backup)", "data_kind": "forecast",
        "observed_at": start.isoformat(),  # reference time of the forecast, not a sensor observation
        "valid_from": start.isoformat(), "valid_to": (start + timedelta(hours=1)).isoformat(),
        "temperature_c": details.get("air_temperature"),
        "humidity_percent": details.get("relative_humidity"),
        "precipitation_mm": next_hour.get("precipitation_amount"),  # None if absent: NOT filled with 0
        "wind_speed_kmh": round(wind_ms * 3.6, 1) if wind_ms is not None else None,
        "weather_code": None,
        "precipitation_basis": "forecast amount for the next hour",
    }


def _http_json(url: str, user_agent: str, timeout: int) -> dict:
    request = Request(url, headers={"User-Agent": user_agent})
    with urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def fetch_open_meteo() -> dict:
    url = (
        "https://api.open-meteo.com/v1/forecast"
        f"?latitude={LOCATION['latitude']}&longitude={LOCATION['longitude']}"
        "&current=temperature_2m,relative_humidity_2m,precipitation,rain,wind_speed_10m,weather_code"
        "&timezone=Asia%2FKolkata"
    )
    return parse_open_meteo(_http_json(url, "ResilMap/1.0", 5))


def fetch_met_norway() -> dict:
    url = (
        "https://api.met.no/weatherapi/locationforecast/2.0/compact"
        f"?lat={LOCATION['latitude']}&lon={LOCATION['longitude']}"
    )
    return parse_met_norway(_http_json(url, "ResilMap/1.0 github.com/ChinmayK18/Resilmap", 8))


DEFAULT_FETCHERS = [("Open-Meteo", fetch_open_meteo), ("MET Norway", fetch_met_norway)]


# ----------------------------------------------------------------- fixtures
_REQUIRED_RAW = {"provider", "data_kind", "observed_at", "temperature_c", "precipitation_mm"}


def _check_raw(raw) -> dict:
    if not isinstance(raw, dict) or not _REQUIRED_RAW <= set(raw):
        raise ValueError("provider reading is missing required fields")
    if raw["data_kind"] not in DATA_KINDS:
        raise ValueError(f"unknown data_kind {raw['data_kind']!r}")
    return raw


def load_fixture(path: Path = FIXTURE_PATH) -> dict:
    return _check_raw(json.loads(Path(path).read_text(encoding="utf-8")))


def raw_to_fixture(raw: dict, captured_at: str) -> dict:
    """Turn a live reading into a saved fixture (used by scripts/refresh_hazard_fixture.py)."""
    fixture = dict(_check_raw(raw))
    fixture["fixture_origin"] = "captured_snapshot"
    fixture["captured_at"] = captured_at
    return fixture


# ----------------------------------------------------------------- normalisation
def _iso_utc(epoch_seconds: float) -> str:
    return datetime.fromtimestamp(epoch_seconds, timezone.utc).isoformat()


def _event(hazard_type, severity, basis, raw, source, status):
    stamp = raw.get("observed_at") or "sample"
    return {
        "hazard_id": f"{hazard_type}|{source}|{stamp}",
        "hazard_type": hazard_type,
        "location": {"type": "point", "latitude": LOCATION["latitude"], "longitude": LOCATION["longitude"]},
        "severity": severity,
        "severity_scale": "0-100 relative index (not a probability)",
        "severity_basis": basis,
        "observed_at": raw.get("observed_at"),   # reference time; for forecast/modelled this is NOT a sensor observation
        "valid_from": raw.get("valid_from"),
        "valid_to": raw.get("valid_to"),
        "source": source,
        "data_kind": raw["data_kind"],
        "retrieval_status": status,
    }


def _banner(status, raw, message):
    if status == "cache_stale":
        return f"LIVE REFRESH FAILED - showing the last good reading ({raw.get('observed_at') or 'time unknown'})."
    if status == "fallback_fixture":
        if raw.get("fixture_origin") == "captured_snapshot":
            return f"CACHED SNAPSHOT captured {raw.get('captured_at')} - not current conditions."
        return "SAMPLE FALLBACK - hand-written sample values, not a live reading. Do not present as current conditions."
    if status == "unavailable":
        return "NO HAZARD DATA AVAILABLE - live sources failed and no usable fixture was found."
    return None


def build_snapshot(raw, *, status, retrieved_at, attempts, cache_age_seconds=None, message=None) -> dict:
    is_fallback = status in ("cache_stale", "fallback_fixture", "unavailable")
    unavailable = []
    hazards = []
    source = None
    conditions = {k: None for k in ("temperature_c", "humidity_percent", "precipitation_mm",
                                    "wind_speed_kmh", "weather_code", "precipitation_basis")}
    data_kind = None
    data_as_of = None

    if raw is None:
        for h in ("heat", "flood"):
            unavailable.append({"hazard_type": h, "reason": "no hazard data available"})
    else:
        provider = raw["provider"]
        source = f"{provider} (stale cache)" if status == "cache_stale" else (
            f"{provider} (captured snapshot)" if status == "fallback_fixture"
            and raw.get("fixture_origin") == "captured_snapshot" else provider)
        data_kind = raw["data_kind"]
        data_as_of = raw.get("observed_at")
        for k in conditions:
            conditions[k] = raw.get(k)

        temp, precip = raw.get("temperature_c"), raw.get("precipitation_mm")
        if temp is not None:
            hazards.append(_event("heat", heat_severity(temp), {
                "formula": "heat_severity: 40 C -> 0, 45 C -> 100, linear, clipped",
                "inputs": {"temperature_c": temp}, "assumptions": []}, raw, source, status))
        else:
            unavailable.append({"hazard_type": "heat", "reason": "temperature not provided by source"})
        if precip is not None:
            hazards.append(_event("flood", rainfall_severity(precip, NORMAL_RAINFALL_MM), {
                "formula": "rainfall_severity: (rainfall / normal) / 4 x 100, capped at 100",
                "inputs": {"precipitation_mm": precip, "precipitation_basis": raw.get("precipitation_basis")},
                "assumptions": [{"name": "normal_rainfall_mm", "value": NORMAL_RAINFALL_MM,
                                 "provenance_type": "assumed",
                                 "note": "unvalidated; check it matches the units of the reading"}]},
                raw, source, status))
        else:
            unavailable.append({"hazard_type": "flood", "reason": "precipitation not provided by source"})

    unavailable.append({"hazard_type": "geomagnetic",
                        "reason": "no space-weather feed connected yet (NOAA SWPC planned)"})

    return {
        "schema_version": SCHEMA_VERSION,
        "location": dict(LOCATION),
        "retrieval": {
            "status": status,
            "retrieved_at": retrieved_at,
            "data_as_of": data_as_of,
            "source": source,
            "data_kind": data_kind,
            "data_note": DATA_NOTES.get(data_kind),
            "is_fallback": is_fallback,
            "banner": _banner(status, raw or {}, message),
            "fixture_origin": (raw or {}).get("fixture_origin") if status == "fallback_fixture" else None,
            "cache_age_seconds": cache_age_seconds,
            "message": message,
            "attempts": attempts,
        },
        "conditions": conditions,
        "hazards": hazards,
        "unavailable_hazards": unavailable,
    }


# ----------------------------------------------------------------- orchestration
class HazardService:
    def __init__(self, fetchers=None, fixture_path=FIXTURE_PATH, ttl=CACHE_TTL_SECONDS, clock=time.time):
        self._fetchers = list(fetchers if fetchers is not None else DEFAULT_FETCHERS)
        self._fixture_path = fixture_path
        self._ttl = ttl
        self._clock = clock
        self._cache = {"raw": None, "stored_at": 0.0}
        self._lock = threading.Lock()

    def get_current(self) -> dict:
        with self._lock:
            now = self._clock()
            retrieved_at = _iso_utc(now)
            cached, age = self._cache["raw"], now - self._cache["stored_at"]

            if cached is not None and age < self._ttl:
                return build_snapshot(cached, status="cache_fresh", retrieved_at=retrieved_at,
                                      attempts=[], cache_age_seconds=int(age))

            attempts = []
            for name, fetch in self._fetchers:
                try:
                    raw = _check_raw(fetch())
                except _FETCH_ERRORS as exc:
                    attempts.append({"provider": name, "ok": False, "error": str(exc)[:200]})
                    continue
                attempts.append({"provider": name, "ok": True, "error": None})
                self._cache = {"raw": raw, "stored_at": now}
                return build_snapshot(raw, status="live_api", retrieved_at=retrieved_at,
                                      attempts=attempts, cache_age_seconds=0)

            failure = "; ".join(f"{a['provider']}: {a['error']}" for a in attempts) or "no providers configured"
            if cached is not None:
                return build_snapshot(cached, status="cache_stale", retrieved_at=retrieved_at, attempts=attempts,
                                      cache_age_seconds=int(age), message=f"Live refresh failed ({failure})")
            try:
                fixture = load_fixture(self._fixture_path)
            except _FETCH_ERRORS as exc:
                return build_snapshot(None, status="unavailable", retrieved_at=retrieved_at, attempts=attempts,
                                      message=f"Live sources failed ({failure}); fixture unusable ({exc})")
            return build_snapshot(fixture, status="fallback_fixture", retrieved_at=retrieved_at, attempts=attempts,
                                  message=f"Live sources failed ({failure}); showing saved fixture")


_default_service = HazardService()


def get_current_hazards() -> dict:
    return _default_service.get_current()
