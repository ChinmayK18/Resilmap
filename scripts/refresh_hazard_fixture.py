#!/usr/bin/env python3
"""
Save a REAL, timestamped weather snapshot as the offline fallback fixture.
Run it with internet access, ideally shortly before the demo:

    python scripts/refresh_hazard_fixture.py

Overwrites data/fixtures/hazards_fallback.json. The app labels it
'CACHED SNAPSHOT captured <time> - not current conditions' whenever it is used.
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from services.hazard_ingestion import FIXTURE_PATH, fetch_met_norway, fetch_open_meteo, raw_to_fixture  # noqa: E402


def main():
    errors = []
    for name, fetch in (("Open-Meteo", fetch_open_meteo), ("MET Norway", fetch_met_norway)):
        try:
            raw = fetch()
            break
        except Exception as exc:  # noqa: BLE001 - report any failure, try next provider
            errors.append(f"{name}: {exc}")
    else:
        sys.exit("Could not fetch a live reading, fixture NOT changed:\n  " + "\n  ".join(errors))
    fixture = raw_to_fixture(raw, datetime.now(timezone.utc).isoformat())
    FIXTURE_PATH.parent.mkdir(parents=True, exist_ok=True)
    FIXTURE_PATH.write_text(json.dumps(fixture, indent=2), encoding="utf-8")
    print(f"Saved {FIXTURE_PATH}\n  provider={fixture['provider']} kind={fixture['data_kind']} "
          f"observed_at={fixture['observed_at']}")


if __name__ == "__main__":
    main()
