"""
Step 2 acceptance tests: hazard ingestion. No network needed (fake providers + fake clock).
Run from the project root:
    python tests/test_hazard_ingestion.py
    python -m pytest tests/test_hazard_ingestion.py -q     (if pytest is installed)
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from services import hazard_ingestion as hi  # noqa: E402

HAZARD_FIELDS = {"hazard_id", "hazard_type", "location", "severity", "observed_at", "valid_from",
                 "valid_to", "source", "data_kind", "retrieval_status"}  # blueprint fields


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def raw(provider="Open-Meteo", kind="modelled", temp=42.5, precip=20.0, observed="2026-11-28T10:00:00+05:30"):
    return {"provider": provider, "data_kind": kind, "observed_at": observed, "valid_from": observed,
            "valid_to": None, "temperature_c": temp, "humidity_percent": 80, "precipitation_mm": precip,
            "wind_speed_kmh": 10.0, "weather_code": 3, "precipitation_basis": "test"}


def ok(r):
    def f():
        f.calls += 1
        return r
    f.calls = 0
    return f


def boom(exc=OSError("network down")):
    def f():
        f.calls += 1
        raise exc
    f.calls = 0
    return f


def svc(fetchers, clock=None, fixture=hi.FIXTURE_PATH):
    return hi.HazardService(fetchers=fetchers, fixture_path=fixture, clock=clock or Clock())


def shape(snap):
    s = {"top": sorted(snap), "retrieval": sorted(snap["retrieval"]),
         "conditions": sorted(snap["conditions"]), "unavail": sorted(snap["unavailable_hazards"][0])}
    if snap["hazards"]:
        s["event"] = sorted(snap["hazards"][0])
    return s


# ---------------------------------------------------------------- tests
def test_live_path_labels_and_severity_match_hand_calculation():
    snap = svc([("Open-Meteo", ok(raw()))]).get_current()
    r = snap["retrieval"]
    assert r["status"] == "live_api" and r["is_fallback"] is False and r["banner"] is None
    assert r["source"] == "Open-Meteo" and r["data_kind"] == "modelled"
    assert "not ground-sensor" in r["data_note"]
    by = {h["hazard_type"]: h for h in snap["hazards"]}
    assert by["heat"]["severity"] == 50.0      # (42.5-40)/5*100
    assert by["flood"]["severity"] == 50.0     # (20/10)/4*100
    assert by["flood"]["severity_basis"]["assumptions"][0]["provenance_type"] == "assumed"


def test_hazard_events_have_all_blueprint_fields():
    snap = svc([("Open-Meteo", ok(raw()))]).get_current()
    for h in snap["hazards"]:
        assert HAZARD_FIELDS <= set(h)
        assert h["retrieval_status"] == "live_api" and h["data_kind"] == "modelled"


def test_cache_is_used_within_ttl_then_refreshed():
    clock, f = Clock(), ok(raw())
    s = svc([("Open-Meteo", f)], clock)
    s.get_current()
    clock.t += 100
    snap = s.get_current()
    assert f.calls == 1 and snap["retrieval"]["status"] == "cache_fresh"
    assert snap["retrieval"]["cache_age_seconds"] == 100 and snap["retrieval"]["is_fallback"] is False
    clock.t += 300
    assert s.get_current()["retrieval"]["status"] == "live_api" and f.calls == 2


def test_backup_provider_used_when_primary_fails_and_labelled_forecast():
    primary = boom()
    backup = ok(raw("MET Norway (backup)", "forecast"))
    snap = svc([("Open-Meteo", primary), ("MET Norway", backup)]).get_current()
    r = snap["retrieval"]
    assert r["status"] == "live_api" and r["data_kind"] == "forecast"
    assert [(a["provider"], a["ok"]) for a in r["attempts"]] == [("Open-Meteo", False), ("MET Norway", True)]
    assert "Forecast" in r["data_note"]


def test_stale_cache_when_all_providers_fail_after_a_good_reading():
    clock, good = Clock(), ok(raw())
    s = svc([("Open-Meteo", good)], clock)
    s.get_current()
    s._fetchers = [("Open-Meteo", boom())]
    clock.t += 1000
    snap = s.get_current()
    r = snap["retrieval"]
    assert r["status"] == "cache_stale" and r["is_fallback"] is True
    assert r["banner"] and "FAILED" in r["banner"] and "stale cache" in r["source"]
    assert r["cache_age_seconds"] == 1000


def test_fixture_fallback_is_never_presented_as_live():
    snap = svc([("Open-Meteo", boom()), ("MET Norway", boom(ValueError("bad json")))]).get_current()
    r = snap["retrieval"]
    assert r["status"] == "fallback_fixture" and r["is_fallback"] is True
    assert r["status"] != "live_api" and r["banner"] and "not a live reading" in r["banner"]
    assert r["data_kind"] == "sample" and r["data_as_of"] is None
    assert r["fixture_origin"] == "hand_written_sample"
    assert all(h["retrieval_status"] == "fallback_fixture" and h["observed_at"] is None for h in snap["hazards"])
    assert len(r["attempts"]) == 2 and not any(a["ok"] for a in r["attempts"])


def test_captured_snapshot_fixture_is_labelled_with_capture_time(tmp_path=None):
    import tempfile
    d = Path(tempfile.mkdtemp())
    fx = hi.raw_to_fixture(raw(), "2026-11-27T18:00:00+00:00")
    (d / "fx.json").write_text(json.dumps(fx))
    snap = svc([("Open-Meteo", boom())], fixture=d / "fx.json").get_current()
    r = snap["retrieval"]
    assert r["status"] == "fallback_fixture" and r["data_kind"] == "modelled"
    assert "CACHED SNAPSHOT captured 2026-11-27T18:00:00+00:00" in r["banner"]
    assert r["source"].endswith("(captured snapshot)")


def test_unavailable_when_everything_fails_and_fixture_missing():
    snap = svc([("Open-Meteo", boom())], fixture=Path("/nonexistent/fixture.json")).get_current()
    r = snap["retrieval"]
    assert r["status"] == "unavailable" and r["is_fallback"] is True and "NO HAZARD DATA" in r["banner"]
    assert snap["hazards"] == [] and snap["conditions"]["temperature_c"] is None
    assert {u["hazard_type"] for u in snap["unavailable_hazards"]} == {"heat", "flood", "geomagnetic"}


def test_invalid_fixture_is_rejected_not_trusted():
    import tempfile
    p = Path(tempfile.mkdtemp()) / "bad.json"
    p.write_text(json.dumps({"provider": "x"}))
    assert svc([("Open-Meteo", boom())], fixture=p).get_current()["retrieval"]["status"] == "unavailable"


def test_same_schema_on_every_path():
    clock = Clock()
    live = svc([("Open-Meteo", ok(raw()))], clock)
    shapes = {"live": shape(live.get_current())}
    clock.t += 10
    shapes["fresh"] = shape(live.get_current())
    clock.t += 1000
    live._fetchers = [("Open-Meteo", boom())]
    shapes["stale"] = shape(live.get_current())
    shapes["fixture"] = shape(svc([("Open-Meteo", boom())]).get_current())
    ref = shapes["live"]
    for name, s in shapes.items():
        assert s == ref, f"schema differs on path {name}: {s} vs {ref}"
    unavailable = shape(svc([("Open-Meteo", boom())], fixture=Path("/nope")).get_current())
    assert {k: v for k, v in unavailable.items() if k != "event"} == {k: v for k, v in ref.items() if k != "event"}


def test_missing_values_stay_missing_not_zero():
    snap = svc([("MET", ok(raw("MET Norway (backup)", "forecast", precip=None)))]).get_current()
    types = {h["hazard_type"] for h in snap["hazards"]}
    assert types == {"heat"} and snap["conditions"]["precipitation_mm"] is None
    assert any(u["hazard_type"] == "flood" and "precipitation" in u["reason"] for u in snap["unavailable_hazards"])


def test_geomagnetic_is_declared_unavailable():
    snap = svc([("Open-Meteo", ok(raw()))]).get_current()
    assert any(u["hazard_type"] == "geomagnetic" for u in snap["unavailable_hazards"])
    assert all(h["hazard_type"] != "geomagnetic" for h in snap["hazards"])


def test_open_meteo_parsing():
    payload = {"current": {"time": "2026-11-28T10:00", "temperature_2m": 31.2, "relative_humidity_2m": 88,
                           "precipitation": 2.5, "rain": 2.5, "wind_speed_10m": 12.0, "weather_code": 61}}
    p = hi.parse_open_meteo(payload)
    assert p["observed_at"] == "2026-11-28T10:00:00+05:30" and p["data_kind"] == "modelled"
    assert p["precipitation_mm"] == 2.5 and p["valid_to"] is None


def test_met_norway_parsing_and_units():
    payload = {"properties": {"timeseries": [{"time": "2026-11-28T04:00:00Z", "data": {
        "instant": {"details": {"air_temperature": 30.0, "relative_humidity": 70, "wind_speed": 5.0}},
        "next_1_hours": {"details": {"precipitation_amount": 1.2}}}}]}}
    p = hi.parse_met_norway(payload)
    assert p["data_kind"] == "forecast" and p["wind_speed_kmh"] == 18.0       # 5 m/s * 3.6
    assert p["precipitation_mm"] == 1.2 and p["valid_to"] == "2026-11-28T05:00:00+00:00"
    del payload["properties"]["timeseries"][0]["data"]["next_1_hours"]
    assert hi.parse_met_norway(payload)["precipitation_mm"] is None            # missing stays missing


def test_repo_fixture_loads_and_is_labelled_sample():
    fx = hi.load_fixture()
    assert fx["data_kind"] == "sample" and fx["observed_at"] is None
    assert fx["fixture_origin"] == "hand_written_sample"


def test_bad_provider_payload_is_treated_as_failure():
    snap = svc([("Open-Meteo", ok({"nonsense": 1}))]).get_current()
    assert snap["retrieval"]["status"] == "fallback_fixture"
    assert snap["retrieval"]["attempts"][0]["ok"] is False


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print("PASS", fn.__name__)
    print(f"\n{len(fns)} tests passed")
