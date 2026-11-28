import os
import smtplib
from email.message import EmailMessage


def send_password_reset(email: str, reset_url: str) -> bool:
    """Send reset mail only when SMTP is fully configured; never log credentials."""
    host = os.getenv("SMTP_HOST", "").strip()
    sender = os.getenv("SMTP_FROM_EMAIL", "").strip()
    if not host or not sender:
        return False
    message = EmailMessage()
    message["Subject"] = "Reset your ResilMap password"
    message["From"] = sender
    message["To"] = email
    message.set_content(f"Use this link to reset your ResilMap password. It expires soon and can only be used once:\n\n{reset_url}\n")
    port = int(os.getenv("SMTP_PORT", "587"))
    with smtplib.SMTP(host, port, timeout=15) as smtp:
        if os.getenv("SMTP_USE_TLS", "true").lower() in {"1", "true", "yes", "on"}:
            smtp.starttls()
        username = os.getenv("SMTP_USERNAME", "")
        if username:
            smtp.login(username, os.getenv("SMTP_PASSWORD", ""))
        smtp.send_message(message)
    return True
