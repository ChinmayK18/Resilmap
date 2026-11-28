from datetime import timezone

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from auth.config import CSRF_COOKIE_NAME, SESSION_COOKIE_NAME
from auth.database import get_db
from auth.models import AuthSession, User
from auth.security import constant_time_equal, token_digest, utc_now


def get_current_session(request: Request, db: Session = Depends(get_db)) -> tuple[User, AuthSession]:
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if not token:
        raise HTTPException(status_code=401, detail="Sign in to continue.")
    session = db.scalar(select(AuthSession).where(AuthSession.token_hash == token_digest(token)))
    now = utc_now()
    if not session or session.expires_at.replace(tzinfo=timezone.utc) <= now:
        if session:
            db.delete(session)
            db.commit()
        raise HTTPException(status_code=401, detail="Your session has expired. Please sign in again.")
    user = db.get(User, session.user_id)
    if not user:
        db.delete(session)
        db.commit()
        raise HTTPException(status_code=401, detail="Your session is no longer valid.")
    return user, session


def require_csrf(request: Request) -> None:
    origin = request.headers.get("origin")
    if origin and origin.rstrip("/") not in request.app.state.allowed_origins:
        raise HTTPException(status_code=403, detail="Request origin is not trusted.")
    cookie_value = request.cookies.get(CSRF_COOKIE_NAME, "")
    header_value = request.headers.get("x-csrf-token", "")
    if not cookie_value or not header_value or not constant_time_equal(cookie_value, header_value):
        raise HTTPException(status_code=403, detail="A valid CSRF token is required.")


def authenticated_mutation(request: Request, identity=Depends(get_current_session)):
    require_csrf(request)
    return identity
