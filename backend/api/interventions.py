"""
ResilMap 2.0 - Step 6 routes: budget-constrained intervention selection.

    GET  /api/interventions/catalog     the assumed action catalog (costs, crews, lead times, effects)
    POST /api/interventions/optimize    pick actions under a budget; baseline vs intervention comparison
Saved results are retrievable with GET /api/simulations/{run_id} (ids start with 'opt_').
"""
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from services.cascade_engine import CascadeInputError
from services.dependency_graph_service import GraphValidationError, load_graph
from services.intervention_optimizer import DEFAULT_CATALOG, OptimizerInputError, optimize
from services.service_survival_service import ServiceModelError

router = APIRouter(tags=["interventions"])


class InitialFailure(BaseModel):
    asset_id: str
    at_hour: float = Field(0, ge=0)


class OptimizeRequest(BaseModel):
    initial_failures: List[InitialFailure]
    budget: float = Field(..., ge=0, description="cost units (assumed, unit-less)")
    resource_limits: Optional[Dict[str, float]] = None       # e.g. {"crews": 5}
    objective: str = "mean_usci"                             # mean_usci | final_usci | min_usci
    max_candidates: int = Field(12, ge=1, le=16)
    min_gain: float = Field(0.001, ge=0, description="materiality threshold on standalone gain; 0 disables")
    include_all_rejected: bool = False                       # default lists at most 10 rows per rejection reason
    time_steps: Optional[List[float]] = None
    backup_hours_by_type: Optional[Dict[str, float]] = None
    backup_hours_by_asset: Optional[Dict[str, float]] = None
    default_threshold: float = 0.5
    service_thresholds: Optional[Dict[str, float]] = None
    usci_weights: Optional[Dict[str, float]] = None
    catalog: Optional[List[Dict[str, Any]]] = None           # override the default (assumed) catalog
    include_scenario: bool = True
    save: bool = True


@router.get("/api/interventions/catalog")
def get_catalog():
    return {"catalog": DEFAULT_CATALOG,
            "note": "Costs, crews, lead times and effect sizes are assumed placeholders, not real prices."}


@router.post("/api/interventions/optimize")
def optimize_interventions(req: OptimizeRequest):
    try:
        graph = load_graph(include_scenario=req.include_scenario)
        return optimize(graph, [f.model_dump() for f in req.initial_failures], req.budget, req.resource_limits,
                        req.objective, req.max_candidates, req.time_steps, req.backup_hours_by_type,
                        req.backup_hours_by_asset, req.default_threshold, req.service_thresholds,
                        req.usci_weights, req.catalog, save=req.save, min_gain=req.min_gain,
                        include_all_rejected=req.include_all_rejected)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc))
    except GraphValidationError as exc:
        raise HTTPException(500, f"Graph data failed validation: {exc}")
    except (CascadeInputError, ServiceModelError, OptimizerInputError) as exc:
        raise HTTPException(422, str(exc))
