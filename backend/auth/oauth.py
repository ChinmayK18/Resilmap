from authlib.integrations.starlette_client import OAuth

from auth.config import GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET

oauth = OAuth()
if GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET:
    oauth.register(
        name="google",
        client_id=GOOGLE_CLIENT_ID,
        client_secret=GOOGLE_CLIENT_SECRET,
        server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
        client_kwargs={"scope": "openid email profile"},
    )


def verified_google_identity(claims: dict) -> tuple[str, str, str]:
    subject = str(claims.get("sub", "")).strip()
    email = str(claims.get("email", "")).strip().lower()
    name = str(claims.get("name", "")).strip()
    verified = claims.get("email_verified")
    if not subject or not email or verified not in (True, "true", "True", 1):
        raise ValueError("Google did not return a verified email identity.")
    return subject, email, name or email.split("@", 1)[0]
