"""Outgoing notifications: email (SMTP) and SMS (Twilio REST API), stdlib only.

When a channel is not configured the message is only logged (development mode) and the
send functions return ``False``.
"""

import base64
import logging
import smtplib
import urllib.parse
import urllib.request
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


def send_sms(to: str, body: str) -> bool:
    sid, token = settings.TWILIO_ACCOUNT_SID, settings.TWILIO_AUTH_TOKEN
    if not (sid and token and settings.TWILIO_FROM):
        log.warning("[sms not configured] to=%s\n%s", to, body)
        return False
    url = f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json"
    data = urllib.parse.urlencode({"To": to, "From": settings.TWILIO_FROM, "Body": body})
    request = urllib.request.Request(url, data=data.encode())
    credentials = base64.b64encode(f"{sid}:{token}".encode()).decode()
    request.add_header("Authorization", f"Basic {credentials}")
    with urllib.request.urlopen(request, timeout=15):
        pass
    return True


def notify_user(user, subject: str, text: str) -> dict[str, bool]:
    """Send ``text`` over the channels the user chose. The alert job will call this."""
    result: dict[str, bool] = {}
    if user.notify_email:
        result["email"] = send_email(user.email, subject, text)
    if user.notify_sms and user.phone:
        result["sms"] = send_sms(user.phone, text)
    return result
