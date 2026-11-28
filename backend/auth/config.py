import os


FRONTEND_URL = os.getenv("FRONTEND_URL", "http://localhost:5173").rstrip("/")
BACKEND_URL = os.getenv("BACKEND_URL", "http://localhost:8000").rstrip("/")
SESSION_COOKIE_NAME = os.getenv("SESSION_COOKIE_NAME", "resilmap_session")
CSRF_COOKIE_NAME = os.getenv("CSRF_COOKIE_NAME", "resilmap_csrf")
COOKIE_SECURE = os.getenv("APP_ENV", "development").lower() == "production"
COOKIE_SAMESITE = os.getenv("SESSION_COOKIE_SAME_SITE", "lax").lower()
RESET_EXPIRE_MINUTES = int(os.getenv("PASSWORD_RESET_TOKEN_EXPIRE_MINUTES", "30"))
GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "")
GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET", "")
GOOGLE_REDIRECT_URI = os.getenv("GOOGLE_REDIRECT_URI", f"{BACKEND_URL}/auth/google/callback")
