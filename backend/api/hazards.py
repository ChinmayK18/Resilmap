from fastapi import APIRouter

from models.schemas import RawHazardInput
from services.hazard_ingestion import get_current_hazards
from risk_engine.hazard_scoring import (
    heat_severity,
    rainfall_severity,
    geomagnetic_severity,
    overall_hazard_score,
)

router = APIRouter(prefix="/api/hazards", tags=["hazards"])


@router.post("/score")
def score_hazards(raw: RawHazardInput):
    """Convert raw weather / space-weather values into 0-100 severities."""
    heat = heat_severity(raw.temperature_c)
    flood = rainfall_severity(raw.rainfall_mm, raw.normal_rainfall_mm)
    geo = geomagnetic_severity(raw.kp_max, raw.ap)

    return {
        "hazards": {"heat": heat, "flood": flood, "geomagnetic": geo},
        "overall_hazard_score": overall_hazard_score(heat, flood, geo),
    }


@router.get("/scenarios")
def get_scenarios():
    """Demonstration hazard inputs for the frontend, not calibrated forecasts."""
    return {
        "normal": {"heat": 10, "flood": 5, "geomagnetic": 5},
        "extreme_heatwave": {"heat": 95, "flood": 5, "geomagnetic": 5},
        "urban_flooding": {"heat": 10, "flood": 95, "geomagnetic": 5},
        "severe_solar_storm": {"heat": 10, "flood": 5, "geomagnetic": 95},
        "heavy_monsoon": {"heat": 25, "flood": 75, "geomagnetic": 10},
        "heatwave_flood": {"heat": 90, "flood": 85, "geomagnetic": 5},
        "solar_storm_flood": {"heat": 10, "flood": 80, "geomagnetic": 90},
        "severe_heat_solar_storm": {"heat": 90, "flood": 5, "geomagnetic": 90},
        "moderate_compound_event": {"heat": 45, "flood": 45, "geomagnetic": 45},
        "compound_disaster": {"heat": 80, "flood": 60, "geomagnetic": 90},
    }


@router.get("/current")
def current_hazards():
    """Normalized latest hazards with source, timestamp, data kind and retrieval status.
    Falls back (clearly labelled) to the last good reading, then to a saved fixture."""
    return get_current_hazards()
