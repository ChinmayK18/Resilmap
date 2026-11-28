# ResilMap authentication

This module adds email/password and Google sign-in to the existing FastAPI service. It uses dedicated `auth_users`, `auth_sessions`, and `auth_password_reset_tokens` tables; it does not change risk, hazard, ML, map, or cascade data flows. The browser receives an HttpOnly session cookie while PostgreSQL stores only a SHA-256 digest of the random session token. Passwords use Argon2id. CSRF is checked for the authenticated logout mutation and a reusable dependency is provided for future authenticated mutations.

## Environment

Copy the repository `.env.example` to `.env` in the project root and fill in local values. Do not commit `.env` or real credentials. The backend reads `DATABASE_URL`, `SECRET_KEY`, `APP_ENV`, `FRONTEND_URL`, `BACKEND_URL`, `SESSION_COOKIE_NAME`, `CSRF_COOKIE_NAME`, `SESSION_COOKIE_SAME_SITE`, `OAUTH_STATE_COOKIE_NAME`, and `PASSWORD_RESET_TOKEN_EXPIRE_MINUTES`. PostgreSQL is the default database. For local work, use one hostname consistently, e.g. Vite at `http://localhost:5173` and the API at `http://localhost:8000`, so SameSite=Lax cookies work.

`SECRET_KEY` must be a random value with at least 32 characters in production. Production cookies are Secure. For a frontend/backend on different sites, configure `SESSION_COOKIE_SAME_SITE=none` and HTTPS for both. CORS allows only the configured `FRONTEND_URL`; the two localhost Vite origins are additionally allowed outside production.

Google OAuth variables are optional. Without both Google client values, the endpoint returns a clear 503 and the frontend explains the failure. Reset email uses optional SMTP settings (`SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL`, `SMTP_USE_TLS`). If the provider is not configured, the generic forgot-password response indicates that no message was sent; it never reveals whether the address belongs to a user.

## Local PostgreSQL and migrations

Create a local PostgreSQL database and role, then set `DATABASE_URL`, for example:

```text
postgresql+psycopg://resilmap:your-local-password@localhost:5432/resilmap
```

From the repository root:

```powershell
python -m pip install -r requirements.txt
alembic -c backend/alembic.ini upgrade head
python -m uvicorn backend.main:app --reload --port 8001
```

The migration creates only the three `auth_*` tables. It does not drop or recreate existing application data. Do not point tests or local migrations at a production database.

Run the frontend from `frontend/` after setting `VITE_API_URL` in `frontend/.env.local` to the backend origin (this workspace currently uses port 8001):

```powershell
npm install
npm run dev
```

## Google Cloud OAuth

Create an OAuth consent screen and a Web application OAuth client in Google Cloud. Add the local frontend origin `http://localhost:5173` as an authorized JavaScript origin and `http://localhost:8001/auth/google/callback` as an authorized redirect URI. Set `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, and `GOOGLE_REDIRECT_URI` in `.env`. The backend performs the authorization-code exchange and requires Google to assert a verified email. A same-email password account is never silently linked; the user must sign in through the existing account first. The frontend callback redirects to the dashboard and establishes the same database-backed session used by password login.

## Render deployment

Keep production settings in the Render service environment, not in repository files. Set `APP_ENV=production`, a strong `SECRET_KEY`, the managed PostgreSQL `DATABASE_URL`, `FRONTEND_URL`, `BACKEND_URL`, the cookie settings, and the Google client values. Configure the Google Cloud authorized redirect URI to the exact deployed backend URL plus `/auth/google/callback`, then use that exact value for `GOOGLE_REDIRECT_URI`. Use HTTPS and set `SESSION_COOKIE_SAME_SITE=none` when the frontend and backend are on different sites. Add any intended production frontend domain through `FRONTEND_URL`; it is the explicit CORS allowlist entry. Run the Alembic upgrade as a deploy/release step before serving authenticated requests.

## API and future integration

Endpoints: `POST /auth/register`, `POST /auth/login`, `GET /auth/google`, `GET /auth/google/callback`, `POST /auth/logout`, `GET /auth/me`, `POST /auth/forgot-password`, and `POST /auth/reset-password`. `GET /auth/me` is the session restoration endpoint. Frontend requests include credentials; the CSRF cookie is paired with `X-CSRF-Token` for logout. New cookie-authenticated state-changing endpoints should use `Depends(authenticated_mutation)` from `auth.dependencies`. No bearer tokens are persisted in browser storage.

The SMTP adapter is intentionally small and replaceable. Password reset tokens are random, short-lived, single-use, stored only as hashes, and all active sessions are revoked after a password reset. Reset URLs are sent only when SMTP is configured. Existing non-auth API routes remain available as before; authorization of those APIs is outside this authentication integration and would require a separately agreed access policy.
