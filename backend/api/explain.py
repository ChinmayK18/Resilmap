"""
ResilMap 2.0 - Step 3 routes: risk explanation, dependency graph, asset profile.
Thin handlers only; all logic lives in services/.

    GET  /api/dependencies          typed graph (evidence labels on every edge)
    GET  /api/assets/{asset_id}     asset profile + provenance + its dependency edges
    POST /api/risk/explain          explainable risk for one asset
"""
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from models.schemas import HazardInput
from services.dependency_graph_service import EVIDENCE_STATUSES, GraphValidationError, load_graph
from services.hazard_ingestion import get_current_hazards
from services.risk_explanation_service import (
    UnscoredAssetError, explain_asset_risk, hazards_from_scenario, hazards_from_snapshot, load_asset,
)

router = APIRouter(tags=["explain"])


class ExplainRequest(BaseModel):
    asset_id: str
    hazards: Optional[HazardInput] = None          # scenario severities (0-100), treated as ASSUMED inputs
    use_current_hazards: bool = False              # or take heat/flood from the current hazard snapshot


def _graph(include_scenario=True):
    try:
        return load_graph(include_scenario=include_scenario)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc))
    except GraphValidationError as exc:
        raise HTTPException(500, f"Graph data failed validation: {exc}")


@router.get("/api/dependencies")
def get_dependencies(evidence_status: Optional[str] = None, sector: Optional[str] = None,
                     include_scenario: bool = True, connected_only: bool = True):
    if evidence_status and evidence_status not in EVIDENCE_STATUSES:
        raise HTTPException(422, f"evidence_status must be one of {list(EVIDENCE_STATUSES)}")
    return _graph(include_scenario).to_dict(evidence_status, sector, connected_only)


@router.get("/api/assets/{asset_id}")
def get_asset_profile(asset_id: str):
    graph = _graph(True)
    node = graph.nodes.get(asset_id)
    if node is None:
        raise HTTPException(404, f"Unknown asset '{asset_id}'")

    def describe(edge, other_key):
        other = graph.nodes[edge[other_key]]
        return {**edge, "other_asset": {"asset_id": other["asset_id"], "name": other["name"],
                                        "asset_type": other["asset_type"], "sector": other["sector"]}}

    try:
        extra = load_asset(asset_id) if not node["is_scenario"] else {}
    except (FileNotFoundError, KeyError):
        extra = {}
    return {"asset": {**extra, **node},
            "depends_on": [describe(e, "from_asset_id") for e in graph.in_edges(asset_id)],
            "supplies": [describe(e, "to_asset_id") for e in graph.out_edges(asset_id)]}


@router.post("/api/risk/explain")
def explain_risk(req: ExplainRequest):
    if req.use_current_hazards:
        hazards = hazards_from_snapshot(get_current_hazards())
    elif req.hazards is not None:
        hazards = hazards_from_scenario(req.hazards.model_dump())
    else:
        raise HTTPException(422, "Provide 'hazards' or set 'use_current_hazards' to true.")
    try:
        return explain_asset_risk(req.asset_id, hazards)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc))
    except KeyError:
        raise HTTPException(404, f"Unknown asset '{req.asset_id}'")
    except UnscoredAssetError as exc:
        raise HTTPException(422, str(exc))
