from datetime import timedelta, timezone

import pytest
from sqlalchemy import select

from auth.models import AuthSession, PasswordResetToken, User
from auth.security import token_digest, utc_now, verify_password
from auth.oauth import verified_google_identity


def register(client, email="person@example.com", password="ResilMapPass123"):
    return client.post("/auth/register", json={"full_name": "Test Person", "email": email, "password": password})


def test_registration_hashes_password_and_restores_session(client):
    http, db_factory = client
    response = register(http)
    assert response.status_code == 201
    assert response.json()["user"]["email"] == "person@example.com"
    user = db_factory().scalar(select(User).where(User.email == "person@example.com"))
    assert user.password_hash != "ResilMapPass123"
    assert verify_password(user.password_hash, "ResilMapPass123")
    assert http.get("/auth/me").json()["user"]["id"] == response.json()["user"]["id"]
    session = db_factory().scalar(select(AuthSession).where(AuthSession.user_id == user.id))
    assert len(session.token_hash) == 64
    assert session.token_hash not in http.cookies.get("resilmap_session", "")
    assert "httponly" in response.headers.get("set-cookie", "").lower()


def test_duplicate_registration_and_invalid_credentials(client):
    http, _ = client
    assert register(http).status_code == 201
    assert register(http).status_code == 409
    http.post("/auth/logout", headers={"X-CSRF-Token": http.cookies.get("resilmap_csrf")})
    response = http.post("/auth/login", json={"email": "person@example.com", "password": "incorrect"})
    assert response.status_code == 401


@pytest.mark.parametrize("remember,expected", [(False, 12), (True, 720)])
def test_login_remember_me_duration(client, remember, expected):
    http, db_factory = client
    register(http)
    http.post("/auth/logout", headers={"X-CSRF-Token": http.cookies.get("resilmap_csrf")})
    response = http.post("/auth/login", json={"email": "person@example.com", "password": "ResilMapPass123", "remember_me": remember})
    assert response.status_code == 200
    user = db_factory().scalar(select(User).where(User.email == "person@example.com"))
    session = db_factory().scalar(select(AuthSession).where(AuthSession.user_id == user.id))
    expires_at = session.expires_at.replace(tzinfo=timezone.utc) if session.expires_at.tzinfo is None else session.expires_at
    assert abs((expires_at - utc_now()).total_seconds() / 3600 - expected) < 2


def test_session_expiry_and_logout_revocation(client):
    http, db_factory = client
    register(http)
    session = db_factory().scalar(select(AuthSession))
    session.expires_at = utc_now() - timedelta(seconds=1)
    db = db_factory(); db.merge(session); db.commit(); db.close()
    assert http.get("/auth/me").status_code == 401
    assert http.post("/auth/logout", headers={"X-CSRF-Token": http.cookies.get("resilmap_csrf")}).status_code == 401


def test_logout_requires_csrf_and_revokes_session(client):
    http, db_factory = client
    register(http)
    assert http.post("/auth/logout").status_code == 403
    response = http.post("/auth/logout", headers={"X-CSRF-Token": http.cookies.get("resilmap_csrf")})
    assert response.status_code == 200
    assert http.get("/auth/me").status_code == 401
    assert db_factory().scalar(select(AuthSession)) is None


def test_google_identity_requires_verified_email_and_rejects_unverified_account(client):
    with pytest.raises(ValueError):
        verified_google_identity({"sub": "123", "email": "person@example.com", "email_verified": False})
    assert verified_google_identity({"sub": "123", "email": "Person@Example.com", "email_verified": True}) == (
        "123", "person@example.com", "person"
    )


def test_google_start_gives_clear_redirect_when_not_configured(client, monkeypatch):
    import auth.router as auth_router
    monkeypatch.setattr(auth_router, "GOOGLE_CLIENT_ID", "")
    monkeypatch.delenv("GOOGLE_CLIENT_SECRET", raising=False)
    http, _ = client
    response = http.get("/auth/google", follow_redirects=False)
    assert response.status_code == 303
    assert "google_unconfigured" in response.headers["location"]


def test_protected_session_endpoint(client):
    http, _ = client
    assert http.get("/auth/me").status_code == 401
    register(http)
    assert http.get("/auth/me").status_code == 200


def test_reset_token_expiration_reuse_and_session_invalidation(client):
    http, db_factory = client
    register(http)
    db = db_factory()
    user = db.scalar(select(User).where(User.email == "person@example.com"))
    token = "one-time-reset-token-for-tests"
    db.add(PasswordResetToken(user_id=user.id, token_hash=token_digest(token), expires_at=utc_now() + timedelta(minutes=10)))
    db.commit(); db.close()
    response = http.post("/auth/reset-password", json={"token": token, "password": "AnotherSecure456"})
    assert response.status_code == 200
    db = db_factory(); user = db.scalar(select(User).where(User.email == "person@example.com"))
    assert verify_password(user.password_hash, "AnotherSecure456")
    assert db.scalar(select(AuthSession)) is None
    db.close()
    assert http.post("/auth/reset-password", json={"token": token, "password": "ThirdSecure789"}).status_code == 400


def test_expired_reset_token_and_forgot_response_does_not_enumerate(client, monkeypatch):
    monkeypatch.delenv("SMTP_HOST", raising=False)
    monkeypatch.delenv("SMTP_FROM_EMAIL", raising=False)
    http, db_factory = client
    register(http)
    db = db_factory(); user = db.scalar(select(User).where(User.email == "person@example.com"))
    token = "expired-reset-token-for-tests"
    db.add(PasswordResetToken(user_id=user.id, token_hash=token_digest(token), expires_at=utc_now() - timedelta(minutes=1)))
    db.commit(); db.close()
    assert http.post("/auth/reset-password", json={"token": token, "password": "AnotherSecure456"}).status_code == 400
    known = http.post("/auth/forgot-password", json={"email": "person@example.com"}).json()
    unknown = http.post("/auth/forgot-password", json={"email": "missing@example.com"}).json()
    assert known == unknown
    assert known["email_delivery_configured"] is False
    assert "not configured" in known["message"] or "configured" in known["message"]


def test_short_password_rejected(client):
    http, _ = client
    assert http.post("/auth/register", json={"full_name": "Short", "email": "short@example.com", "password": "weak1"}).status_code == 422
