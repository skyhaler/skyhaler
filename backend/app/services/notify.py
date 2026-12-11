"""Outgoing notifications: email over SMTP, stdlib only.

When SMTP is not configured the message is only logged (development mode) and the send
function returns ``False``.
"""

import logging
import smtplib
from email.message import EmailMessage

from app.core.config import settings

log = logging.getLogger("skyhaler.notify")


def send_email(to: str, subject: str, body: str) -> bool:
    if not settings.SMTP_HOST:
        log.warning("[email not configured] to=%s subject=%s\n%s", to, subject, body)
        return False
    msg = EmailMessage()
    msg["From"] = settings.SMTP_FROM or settings.SMTP_USER
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=15) as smtp:
        smtp.starttls()
        if settings.SMTP_USER:
            smtp.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
        smtp.send_message(msg)
    return True


def notify_user(user, subject: str, text: str) -> bool:
    """Email ``text`` to the user. The alert job will call this."""
    return send_email(user.email, subject, text)
