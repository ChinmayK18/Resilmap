"""
ResilMap 2.0 - Step 7 route: evidence-grounded briefing.

    POST /api/briefings/generate    body: {"run_id": "opt_..."}   (a run saved by /api/interventions/optimize)

The briefing is built only from the saved run's structured output. Every number carries an evidence ID, and the
briefing is validated against the run before it is returned; a briefing that fails validation is never sent.
"""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from services.briefing_service import BriefingInputError, generate_briefing
from services.cascade_engine import load_run

router = APIRouter(tags=["briefings"])


class BriefingRequest(BaseModel):
    run_id: str


@router.post("/api/briefings/generate")
def generate(req: BriefingRequest):
    if not req.run_id.startswith("opt_"):
        raise HTTPException(422, "run_id must be an optimizer run id (starts with 'opt_'). "
                                 "Run POST /api/interventions/optimize with save=true first.")
    try:
        run = load_run(req.run_id)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc))
    try:
        briefing = generate_briefing(run)
    except BriefingInputError as exc:
        raise HTTPException(422, str(exc))
    if not briefing["validation"]["ok"]:                      # never return an ungrounded briefing
        raise HTTPException(500, {"message": "Briefing failed grounding validation.",
                                  "errors": briefing["validation"]["errors"]})
    return briefing
