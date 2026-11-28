"""
ResilMap 2.0 - Step 4 routes: time-stepped cascade runs.

    POST /api/simulations/run          cascade + service survival + USCI (saves inputs + result)
    GET  /api/simulations/{run_id}     reload a saved run
"""
from typing import Dict, List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from services.cascade_engine import CascadeInputError, load_run
from services.dependency_graph_service import GraphValidationError, load_graph
from services.service_survival_service import ServiceModelError, run_full

router = APIRouter(tags=["simulations"])


class InitialFailure(BaseModel):
    asset_id: str
    at_hour: float = Field(0, ge=0)


class RunRequest(BaseModel):
    initial_failures: List[InitialFailure]
    time_steps: Optional[List[float]] = None                 # default 0, 2, 4, 8, 12 hours
    backup_hours_by_type: Optional[Dict[str, float]] = None  # overrides the assumed defaults
    backup_hours_by_asset: Optional[Dict[str, float]] = None
    default_threshold: float = 0.5                           # theta: a service 'fails' below this availability
    service_thresholds: Optional[Dict[str, float]] = None    # per-sector theta overrides
    usci_weights: Optional[Dict[str, float]] = None          # must name every modelled sector and sum to 1
    sensitivity: bool = False                                # also run backup x0.5 / x1 / x1.5
    include_scenario: bool = True                            # illustrative water/telecom/fire assets
    save: bool = True


@router.post("/api/simulations/run")
def run_simulation(req: RunRequest):
    try:
        graph = load_graph(include_scenario=req.include_scenario)
        return run_full(graph, [f.model_dump() for f in req.initial_failures], req.time_steps,
                        req.backup_hours_by_type, req.backup_hours_by_asset, req.default_threshold,
                        req.service_thresholds, req.usci_weights, req.sensitivity, save=req.save)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc))
    except GraphValidationError as exc:
        raise HTTPException(500, f"Graph data failed validation: {exc}")
    except (CascadeInputError, ServiceModelError) as exc:
        raise HTTPException(422, str(exc))


@router.get("/api/simulations/{run_id}")
def get_run(run_id: str):
    try:
        return load_run(run_id)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc))
