#!/usr/bin/env python3
"""
ResilMap 2.0 - Step 1: normalize assets and dependency edges.

Reads the EXISTING project data (data/processed/*.csv) and writes new files to
data/normalized/. Nothing in data/processed/ is modified.

Run from the project root:
    python scripts/normalize_data.py

Outputs (data/normalized/):
    assets_normalized.csv    real assets + provenance + data quality
    dependency_edges.csv     typed edges (all 'inferred': proximity-based)
    scenario_assets.csv      ILLUSTRATIVE water/telecom/fire assets (not real)
    scenario_edges.csv       ILLUSTRATIVE edges (evidence_status = scenario)
    normalization_report.json counts + anything that could not be resolved

Honesty rules enforced here:
  * Geographic nearness is NOT a confirmed dependency -> evidence_status 'inferred'.
  * Nothing is marked 'verified' (no authoritative dependency evidence exists in the repo).
  * Unknown values stay unknown ('unknown' / empty), they are not filled in.
  * Scenario assets/edges live in separate files so they can never be mistaken for real data.
"""
import json
import math
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "processed"
OUT = ROOT / "data" / "normalized"

ASSETS_CSV = RAW / "mumbai_infrastructure_assets.csv"
LINKS_CSV = RAW / "hospital_substation_links.csv"

SECTOR = {"Hospital": "healthcare", "Substation": "energy", "Power Station": "energy"}

SOURCE = {
    "Hospital": "data/processed/mumbai_hospitals.csv (upstream publisher not documented in repo)",
    "Substation": "data/processed/mumbai_substations_msetcl.csv (file name indicates MSETCL)",
    "Power Station": "data/processed/mumbai_power_stations_cea.csv (file name indicates CEA)",
}

# ASSUMED by asset type (not measured). Editable; documented in criticality_basis.
CRITICALITY = {"Hospital": 5, "Substation": 4, "Power Station": 4}

# Sanity box around Greater Mumbai (only used to FLAG, never to drop).
BBOX = dict(lat_min=18.85, lat_max=19.35, lon_min=72.75, lon_max=73.10)

DIST_TOLERANCE_KM = 0.05

ASSET_COLUMNS = [
    "asset_id", "name", "asset_type", "sector", "latitude", "longitude",
    "criticality", "criticality_basis", "capacity_value", "capacity_unit",
    "source", "source_date", "data_quality", "data_quality_notes",
    "location_basis", "status_known",
]
EDGE_COLUMNS = [
    "edge_id", "from_asset_id", "to_asset_id", "dependency_type", "direction",
    "impact_rule", "evidence_status", "source", "confidence",
    "strength", "distance_km", "notes",
]


def haversine_km(lat1, lon1, lat2, lon2):
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def build_assets(raw: pd.DataFrame) -> pd.DataFrame:
    dup_names = set(raw[raw.duplicated("Asset_Name", keep=False)]["Asset_Name"])
    rows = []
    for r in raw.itertuples(index=False):
        has_xy = pd.notna(r.Latitude) and pd.notna(r.Longitude)
        notes = []
        quality = "ok"
        if not has_xy:
            quality = "missing_coordinates"
            notes.append("no coordinates in source; cannot be mapped or used for distance")
        elif not (BBOX["lat_min"] <= r.Latitude <= BBOX["lat_max"]
                  and BBOX["lon_min"] <= r.Longitude <= BBOX["lon_max"]):
            quality = "outside_expected_area"
            notes.append("coordinates outside the Greater Mumbai sanity box")
        if r.Asset_Name in dup_names and r.Asset_Type == "Hospital":
            notes.append("duplicate_name: another hospital shares this name")

        cap = r.Capacity
        if r.Asset_Type == "Substation":
            cap_value, cap_unit = (float(cap) if cap else None), "kV (voltage level; source column 'Capacity')"
        elif r.Asset_Type == "Power Station":
            cap_value, cap_unit = (float(cap) if cap else None), "MW (single generating unit)"
            notes.append("row is one generating unit, not a whole plant")
            if str(r.Asset_Name).upper() == "TARAPUR":
                notes.append("name suggests a plant outside Mumbai city; verify relevance to the Mumbai grid")
        else:
            # Capacity 0 is a placeholder in the source, i.e. unknown.
            cap_value = float(cap) if cap and cap > 0 else None
            cap_unit = "unknown (source column 'Capacity')"
            if cap_value is None:
                notes.append("capacity unknown (source value 0)")

        rows.append(dict(
            asset_id=r.Asset_ID, name=r.Asset_Name, asset_type=r.Asset_Type,
            sector=SECTOR[r.Asset_Type],
            latitude=r.Latitude if has_xy else None, longitude=r.Longitude if has_xy else None,
            criticality=CRITICALITY[r.Asset_Type], criticality_basis="assumed_by_asset_type",
            capacity_value=cap_value, capacity_unit=cap_unit,
            source=SOURCE[r.Asset_Type], source_date="unknown",
            data_quality=quality, data_quality_notes="; ".join(notes),
            location_basis="source_coordinates" if has_xy else "missing",
            status_known=False,
        ))
    return pd.DataFrame(rows, columns=ASSET_COLUMNS)


def build_edges(assets: pd.DataFrame, links: pd.DataFrame):
    subs = {r.name: r for r in assets[assets.asset_type == "Substation"].itertuples()}
    hosp = assets[assets.asset_type == "Hospital"]
    by_name = {n: g for n, g in hosp.groupby("name")}

    edges, unresolved = [], []
    for l in links.itertuples(index=False):
        sub = subs.get(l.Substation_Name)
        cands = by_name.get(l.Hospital_Name)
        if sub is None or cands is None:
            unresolved.append(dict(substation=l.Substation_Name, hospital=l.Hospital_Name, reason="name not found"))
            continue
        chosen = None
        if len(cands) == 1:
            chosen = cands.iloc[0]
        else:
            ok = []
            for c in cands.itertuples():
                if pd.isna(c.latitude):
                    continue
                d = haversine_km(sub.latitude, sub.longitude, c.latitude, c.longitude)
                if abs(d - l.Distance_km) <= DIST_TOLERANCE_KM:
                    ok.append(c)
            if len(ok) == 1:
                chosen = cands[cands.asset_id == ok[0].asset_id].iloc[0]
            else:
                unresolved.append(dict(substation=l.Substation_Name, hospital=l.Hospital_Name,
                                       reason=f"{len(cands)} hospitals share this name; {len(ok)} match the stated distance"))
                continue
        edges.append(dict(
            edge_id=f"E_{sub.asset_id}_{chosen['asset_id']}",
            from_asset_id=sub.asset_id, to_asset_id=chosen["asset_id"],
            dependency_type="power_supply", direction="from_to",
            impact_rule="power_loss_after_backup",
            evidence_status="inferred",
            source="data/processed/hospital_substation_links.csv",
            confidence="low",
            strength=float(l.Dependency_Strength), distance_km=float(l.Distance_km),
            notes="Proximity-based (<=5 km). Geographic nearness, NOT a confirmed feeder connection.",
        ))
    return pd.DataFrame(edges, columns=EDGE_COLUMNS), unresolved


def build_scenario(assets: pd.DataFrame, edges: pd.DataFrame):
    """Illustrative non-energy/healthcare assets so the cascade spans several sectors.
    Placed near SUB_1 (220kV BORIVALI). NOT real facilities."""
    base = assets[assets.asset_id == "SUB_1"].iloc[0]
    def sc(aid, name, atype, sector, dlat, dlon, crit):
        return dict(
            asset_id=aid, name=name, asset_type=atype, sector=sector,
            latitude=round(base.latitude + dlat, 5), longitude=round(base.longitude + dlon, 5),
            criticality=crit, criticality_basis="assumed_by_asset_type",
            capacity_value=None, capacity_unit="unknown",
            source="scenario_definition (not a real facility)", source_date="unknown",
            data_quality="scenario_illustrative",
            data_quality_notes="illustrative placement near SUB_1; replace with real data if available",
            location_basis="illustrative", status_known=False)
    sc_assets = pd.DataFrame([
        sc("SCN_WTR_1", "Scenario pumping station (illustrative)", "Pumping Station", "water", 0.004, -0.003, 4),
        sc("SCN_TEL_1", "Scenario telecom tower (illustrative)", "Telecom Tower", "telecom", -0.003, 0.002, 3),
        sc("SCN_FIRE_1", "Scenario fire station (illustrative)", "Fire Station", "public_safety", 0.002, 0.005, 5),
    ], columns=ASSET_COLUMNS)

    # Nearest hospital (with coordinates) that SUB_1 is linked to -> depends on the water station.
    sub_edges = edges[edges.from_asset_id == "SUB_1"].sort_values("distance_km")
    target = sub_edges.iloc[0]["to_asset_id"]

    def se(eid, f, t, dtype, rule, note):
        return dict(edge_id=eid, from_asset_id=f, to_asset_id=t, dependency_type=dtype, direction="from_to",
                    impact_rule=rule, evidence_status="scenario", source="scenario_definition",
                    confidence="assumed", strength=None, distance_km=None, notes=note)
    sc_edges = pd.DataFrame([
        se("S_SUB_1_WTR", "SUB_1", "SCN_WTR_1", "power_supply", "power_loss_after_backup", "Scenario-defined: assumed power feed"),
        se("S_SUB_1_TEL", "SUB_1", "SCN_TEL_1", "power_supply", "power_loss_after_backup", "Scenario-defined: assumed power feed"),
        se("S_SUB_1_FIRE", "SUB_1", "SCN_FIRE_1", "power_supply", "power_loss_after_backup", "Scenario-defined: assumed power feed"),
        se("S_WTR_HOSP", "SCN_WTR_1", target, "water_supply", "supply_loss_degrades_service", "Scenario-defined: hospital assumed to depend on this water supply"),
        se("S_TEL_FIRE", "SCN_TEL_1", "SCN_FIRE_1", "communications", "supply_loss_degrades_service", "Scenario-defined: dispatch assumed to depend on this tower"),
    ], columns=EDGE_COLUMNS)
    return sc_assets, sc_edges


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    raw = pd.read_csv(ASSETS_CSV)
    links = pd.read_csv(LINKS_CSV)

    assets = build_assets(raw)
    edges, unresolved = build_edges(assets, links)
    sc_assets, sc_edges = build_scenario(assets, edges)

    assets.to_csv(OUT / "assets_normalized.csv", index=False)
    edges.to_csv(OUT / "dependency_edges.csv", index=False)
    sc_assets.to_csv(OUT / "scenario_assets.csv", index=False)
    sc_edges.to_csv(OUT / "scenario_edges.csv", index=False)

    report = dict(
        assets_total=int(len(assets)),
        assets_by_type=assets.asset_type.value_counts().to_dict(),
        assets_by_data_quality=assets.data_quality.value_counts().to_dict(),
        missing_coordinates_by_type=assets[assets.data_quality == "missing_coordinates"].asset_type.value_counts().to_dict(),
        edges_total=int(len(edges)),
        edges_by_evidence_status=edges.evidence_status.value_counts().to_dict(),
        source_links_total=int(len(links)),
        unresolved_links=unresolved,
        scenario_assets=int(len(sc_assets)), scenario_edges=int(len(sc_edges)),
    )
    (OUT / "normalization_report.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
