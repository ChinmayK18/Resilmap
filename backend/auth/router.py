from datetime import timedelta
import os

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from auth.config import (
    COOKIE_SAMESITE, COOKIE_SECURE, CSRF_COOKIE_NAME, FRONTEND_URL,
    GOOGLE_CLIENT_ID, GOOGLE_REDIRECT_URI, RESET_EXPIRE_MINUTES, SESSION_COOKIE_NAME,
)
from auth.database import get_db
from auth.dependencies import get_current_session, require_csrf
from auth.email import send_password_reset
from auth.models import AuthSession, PasswordResetToken, User
from auth.oauth import oauth, verified_google_identity
from auth.schemas import ForgotPasswordRequest, LoginRequest, RegisterRequest, ResetPasswordRequest
from auth.security import hash_password, new_secret, session_expiry, token_digest, utc_now, verify_password

router = APIRouter(prefix="/auth", tags=["authentication"])


def public_user(user: User) -> dict:
    return {"id": str(user.id), "full_name": user.full_name, "email": user.email}


def establish_session(response: Response, db: Session, user: User, remember_me: bool = False) -> str:
    token = new_secret()
    expires_at = session_expiry(remember_me)
    db.add(AuthSession(user_id=user.id, token_hash=token_digest(token), expires_at=expires_at))
    db.commit()
    max_age = int((expires_at - utc_now()).total_seconds())
    csrf = new_secret()
    response.set_cookie(SESSION_COOKIE_NAME, token, max_age=max_age, expires=max_age, httponly=True,
                        secure=COOKIE_SECURE, samesite=COOKIE_SAMESITE, path="/")
    response.set_cookie(CSRF_COOKIE_NAME, csrf, max_age=max_age, expires=max_age, httponly=False,
                        secure=COOKIE_SECURE, samesite=COOKIE_SAMESITE, path="/")
    return csrf


def clear_session_cookies(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE_NAME, path="/", httponly=True, secure=COOKIE_SECURE, samesite=COOKIE_SAMESITE)
    response.delete_cookie(CSRF_COOKIE_NAME, path="/", httponly=False, secure=COOKIE_SECURE, samesite=COOKIE_SAMESITE)


def ensure_utc(value):
    return value.replace(tzinfo=utc_now().tzinfo) if value.tzinfo is None else value


@router.post("/register", status_code=201)
def register(payload: RegisterRequest, response: Response, db: Session = Depends(get_db)):
    user = User(full_name=payload.full_name, email=payload.email, password_hash=hash_password(payload.password))
    db.add(user)
    try:
        db.flush()
        csrf_token = establish_session(response, db, user)
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="An account with this email already exists.") from None
    return {"user": public_user(user), "csrf_token": csrf_token}


@router.post("/login")
def login(payload: LoginRequest, response: Response, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.email == payload.email))
    if not user or not user.password_hash or not verify_password(user.password_hash, payload.password):
        raise HTTPException(status_code=401, detail="Email or password is incorrect.")
    csrf_token = establish_session(response, db, user, payload.remember_me)
    return {"user": public_user(user), "csrf_token": csrf_token}


@router.get("/me")
def me(request: Request, response: Response, identity=Depends(get_current_session)):
    user, session = identity
    csrf_token = request.cookies.get(CSRF_COOKIE_NAME, "")
    if not csrf_token:
        csrf_token = new_secret()
        seconds = max(0, int((ensure_utc(session.expires_at) - utc_now()).total_seconds()))
        response.set_cookie(CSRF_COOKIE_NAME, csrf_token, max_age=seconds, expires=seconds, httponly=False,
                            secure=COOKIE_SECURE, samesite=COOKIE_SAMESITE, path="/")
    return {"user": public_user(user), "expires_at": session.expires_at.isoformat(),
            "csrf_token": csrf_token}


@router.post("/logout")
def logout(request: Request, response: Response, identity=Depends(get_current_session), db: Session = Depends(get_db)):
    require_csrf(request)
    _, session = identity
    db.delete(session)
    db.commit()
    clear_session_cookies(response)
    return {"message": "Signed out."}


@router.get("/google")
async def google_login(request: Request):
    if not GOOGLE_CLIENT_ID or not os.getenv("GOOGLE_CLIENT_SECRET"):
        return RedirectResponse(f"{FRONTEND_URL}/#login?auth_error=google_unconfigured", status_code=303)
    return await oauth.google.authorize_redirect(request, GOOGLE_REDIRECT_URI)


@router.get("/google/callback")
async def google_callback(request: Request, db: Session = Depends(get_db)):
    if not GOOGLE_CLIENT_ID or not os.getenv("GOOGLE_CLIENT_SECRET"):
        return RedirectResponse(f"{FRONTEND_URL}/#login?auth_error=google", status_code=303)
    try:
        token = await oauth.google.authorize_access_token(request)
        claims = token.get("userinfo") or await oauth.google.parse_id_token(request, token)
        subject, email, name = verified_google_identity(dict(claims))
    except Exception:
        return RedirectResponse(f"{FRONTEND_URL}/#login?auth_error=google", status_code=303)

    user = db.scalar(select(User).where(User.google_id == subject))
    if user is None:
        existing = db.scalar(select(User).where(User.email == email))
        if existing:
            return RedirectResponse(f"{FRONTEND_URL}/#login?auth_error=account_exists", status_code=303)
        user = User(full_name=name, email=email, google_id=subject)
        db.add(user)
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            return RedirectResponse(f"{FRONTEND_URL}/#login?auth_error=account_exists", status_code=303)

    response = RedirectResponse(f"{FRONTEND_URL}/#dashboard", status_code=303)
    establish_session(response, db, user)
    request.session.clear()
    return response


@router.post("/forgot-password")
def forgot_password(payload: ForgotPasswordRequest, db: Session = Depends(get_db)):
    # Keep the response identical for all addresses to prevent account enumeration.
    user = db.scalar(select(User).where(User.email == payload.email))
    if user and user.password_hash:
        token = new_secret()
        db.add(PasswordResetToken(user_id=user.id, token_hash=token_digest(token),
                                  expires_at=utc_now() + timedelta(minutes=RESET_EXPIRE_MINUTES)))
        db.commit()
        reset_url = f"{FRONTEND_URL}/#reset-password?token={token}"
        try:
            delivered = send_password_reset(user.email, reset_url)
        except Exception:
            delivered = False
        if not delivered:
            db.execute(delete(PasswordResetToken).where(PasswordResetToken.token_hash == token_digest(token)))
            db.commit()
    delivery_configured = bool(os.getenv("SMTP_HOST", "").strip() and os.getenv("SMTP_FROM_EMAIL", "").strip())
    return {
        "message": "If a password account exists and email delivery is configured, a reset link will arrive shortly.",
        "email_delivery_configured": delivery_configured,
    }


@router.post("/reset-password")
def reset_password(payload: ResetPasswordRequest, response: Response, db: Session = Depends(get_db)):
    reset = db.scalar(select(PasswordResetToken).where(PasswordResetToken.token_hash == token_digest(payload.token)))
    if not reset or reset.used_at or ensure_utc(reset.expires_at) <= utc_now():
        raise HTTPException(status_code=400, detail="This password reset link is invalid or expired.")
    user = db.get(User, reset.user_id)
    if not user:
        raise HTTPException(status_code=400, detail="This password reset link is invalid or expired.")
    now = utc_now()
    user.password_hash = hash_password(payload.password)
    user.updated_at = now
    reset.used_at = now
    db.execute(delete(AuthSession).where(AuthSession.user_id == user.id))
    db.execute(delete(PasswordResetToken).where(PasswordResetToken.user_id == user.id, PasswordResetToken.id != reset.id))
    db.commit()
    clear_session_cookies(response)
    return {"message": "Your password has been reset. Sign in with your new password."}


# Reusable dependency for future cookie-authenticated mutations in this module:
# Depends(authenticated_mutation) validates both the signed-in session and CSRF token.
from auth.dependencies import authenticated_mutation as authenticated_mutation  # noqa: E402,F401
