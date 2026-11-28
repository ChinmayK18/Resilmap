"""
Resilience Map - FastAPI backend entry point.

Run from the PROJECT ROOT (the folder that contains backend/, simulation/ and data/):

    uvicorn backend.main:app --reload

Docs: http://127.0.0.1:8000/docs
"""

import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BACKEND_DIR.parent

# backend/ lets modules import `api`, `services`, `risk_engine`;
# the project root lets the backend import the team's `simulation` package.
for path in (BACKEND_DIR, PROJECT_ROOT):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from dotenv import load_dotenv  # noqa: E402
load_dotenv(PROJECT_ROOT / ".env")

from fastapi import FastAPI                               # noqa: E402
from fastapi.middleware.cors import CORSMiddleware        # noqa: E402
from starlette.middleware.sessions import SessionMiddleware  # noqa: E402
import os                                                  # noqa: E402
import secrets                                              # noqa: E402

<<<<<<< HEAD
from api import general, hazards, risk, ml, simulation, cascade  # noqa: E402
from auth.router import router as auth_router               # noqa: E402

FRONTEND_URL = os.getenv("FRONTEND_URL", "http://localhost:5173").rstrip("/")
APP_ENV = os.getenv("APP_ENV", "development").lower()
SECRET_KEY = os.getenv("SECRET_KEY", "")
if APP_ENV == "production" and not os.getenv("DATABASE_URL"):
    raise RuntimeError("Set DATABASE_URL to the managed PostgreSQL database in production.")
if APP_ENV == "production" and len(SECRET_KEY) < 32:
    raise RuntimeError("Set SECRET_KEY to a random value of at least 32 characters in production.")
ALLOWED_ORIGINS = list(dict.fromkeys([
    FRONTEND_URL,
    *(["http://localhost:5173", "http://127.0.0.1:5173"] if APP_ENV != "production" else []),
]))
=======
from api import general, hazards, risk, ml, simulation, cascade, explain, simulation_runs, interventions, briefings  # noqa: E402
>>>>>>> 40be1aee5028db01ac3ef34fff234b54481c4838

app = FastAPI(
    title="Resilience Map API",
    description="Earth + space weather infrastructure risk, ML anomaly "
                "scores and cascade results.",
    version="0.3.0",
)
app.state.allowed_origins = ALLOWED_ORIGINS

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
    allow_credentials=True,
)

app.add_middleware(
    SessionMiddleware,
    secret_key=SECRET_KEY or secrets.token_urlsafe(48),
    same_site=os.getenv("SESSION_COOKIE_SAME_SITE", "lax"),
    https_only=APP_ENV == "production",
    session_cookie=os.getenv("OAUTH_STATE_COOKIE_NAME", "resilmap_oauth_state"),
)

app.include_router(general.router)
app.include_router(hazards.router)
app.include_router(risk.router)
app.include_router(ml.router)
app.include_router(simulation.router)
app.include_router(cascade.router)
<<<<<<< HEAD
app.include_router(auth_router)
=======
app.include_router(explain.router)
app.include_router(simulation_runs.router)
app.include_router(interventions.router)
app.include_router(briefings.router)
>>>>>>> 40be1aee5028db01ac3ef34fff234b54481c4838
