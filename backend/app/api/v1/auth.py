"""Accounts: email + password, email verified with an emailed code, notification preferences."""

import hashlib
import hmac
import logging
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, field_validator
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.api.v1.risk import get_db
from app.models import AuthToken, User
from app.services import notify

log = logging.getLogger("skyhaler.auth")
router = APIRouter(tags=["auth"])

EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]{2,}$")
MIN_PASSWORD = 8
CODE_TTL = timedelta(minutes=10)
SESSION_TTL = timedelta(days=30)
RESEND_AFTER = timedelta(seconds=60)
MAX_ATTEMPTS = 5
BAD_CODE = "Invalid or expired code. Request a new one."
BAD_LOGIN = "Wrong email or password."


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _code_hash(user_id: int, code: str) -> str:
    return _hash(f"{user_id}:{code}")


def _scrypt(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"scrypt${salt.hex()}${_scrypt(password, salt).hex()}"


def check_password(password: str, stored: Optional[str]) -> bool:
    if not stored:
        return False
    try:
        _, salt_hex, digest_hex = stored.split("$")
        digest = _scrypt(password, bytes.fromhex(salt_hex))
    except ValueError:
        return False
    return hmac.compare_digest(digest.hex(), digest_hex)


class EmailRequest(BaseModel):
    email: str

    @field_validator("email")
    @classmethod
    def _valid_email(cls, value: str) -> str:
        value = value.strip().lower()
        if not EMAIL_RE.match(value):
            raise ValueError("invalid email address")
        return value


class RegisterRequest(EmailRequest):
    password: str
    account_type: Literal["citizen", "city_hall"] = "citizen"

    @field_validator("password")
    @classmethod
    def _valid_password(cls, value: str) -> str:
        if len(value) < MIN_PASSWORD:
            raise ValueError(f"password must have at least {MIN_PASSWORD} characters")
        return value


class LoginRequest(EmailRequest):
    password: str


class VerifyRequest(EmailRequest):
    code: str


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    email: str
    role: str


class SessionOut(BaseModel):
    token: str
    user: UserOut


def _role_for(body: "RegisterRequest") -> str:
    """Demo choice: anyone who signs up as city hall gets the admin role."""
    return "admin" if body.account_type == "city_hall" else "user"


def _purge_expired(db: Session, now: datetime) -> None:
    """Expired codes and sessions are useless; delete them whenever a new one is created."""
    db.execute(delete(AuthToken).where(AuthToken.expires_at < now))


def _send_code(db: Session, user: User) -> bool:
    """Create a fresh 6-digit code for the user and email it. Returns False in dev mode."""
    now = _now()
    last = db.scalar(
        select(AuthToken)
        .where(AuthToken.user_id == user.id, AuthToken.kind == "code")
        .order_by(AuthToken.created_at.desc())
    )
    if last is not None and now - last.created_at < RESEND_AFTER:
        raise HTTPException(status_code=429, detail="Wait a minute before requesting a new code.")

    code = f"{secrets.randbelow(10**6):06d}"
    _purge_expired(db, now)
    db.execute(delete(AuthToken).where(AuthToken.user_id == user.id, AuthToken.kind == "code"))
    db.add(
        AuthToken(
            user_id=user.id,
            kind="code",
            token_hash=_code_hash(user.id, code),
            expires_at=now + CODE_TTL,
        )
    )
    db.commit()
    try:
        return notify.send_email(
            user.email,
            "Confirm your Skyhaler email",
            f"Your Skyhaler confirmation code is {code}. It expires in 10 minutes.\n\n"
            "If you did not create an account, you can ignore this email.",
        )
    except Exception:
        log.exception("could not send the confirmation email")
        raise HTTPException(status_code=502, detail="Could not send the email. Try again later.")


def _open_session(db: Session, user: User) -> SessionOut:
    now = _now()
    _purge_expired(db, now)
    raw = secrets.token_urlsafe(32)
    db.add(
        AuthToken(
            user_id=user.id, kind="session", token_hash=_hash(raw), expires_at=now + SESSION_TTL
        )
    )
    user.last_login_at = now
    db.commit()
    db.refresh(user)
    return SessionOut(token=raw, user=UserOut.model_validate(user))


def _session_row(authorization: Optional[str], db: Session) -> Optional[AuthToken]:
    if not authorization or not authorization.lower().startswith("bearer "):
        return None
    return db.scalar(
        select(AuthToken).where(
            AuthToken.kind == "session",
            AuthToken.token_hash == _hash(authorization[7:].strip()),
            AuthToken.expires_at > _now(),
        )
    )


def current_user(
    authorization: Optional[str] = Header(None), db: Session = Depends(get_db)
) -> User:
    row = _session_row(authorization, db)
    if row is None:
        raise HTTPException(status_code=401, detail="Not signed in.")
    return db.get(User, row.user_id)


def optional_user(
    authorization: Optional[str] = Header(None), db: Session = Depends(get_db)
) -> Optional[User]:
    row = _session_row(authorization, db)
    return db.get(User, row.user_id) if row is not None else None


def require_admin(user: User = Depends(current_user)) -> User:
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin access only.")
    return user


@router.post("/auth/register")
def register(body: RegisterRequest, db: Session = Depends(get_db)):
    role = _role_for(body)
    user = db.scalar(select(User).where(User.email == body.email))
    if user is not None and user.email_verified:
        raise HTTPException(
            status_code=409, detail="This email is already registered. Sign in instead."
        )
    if user is None:
        user = User(email=body.email)
        db.add(user)
    # An unverified account can be registered again (wrong password, lost code).
    user.password_hash = hash_password(body.password)
    user.role = role
    db.flush()
    return {"delivered": _send_code(db, user)}


@router.post("/auth/resend-code")
def resend_code(body: EmailRequest, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.email == body.email))
    if user is None or user.email_verified:
        raise HTTPException(status_code=400, detail="Nothing to confirm for this email.")
    return {"delivered": _send_code(db, user)}


@router.post("/auth/verify", response_model=SessionOut)
def verify(body: VerifyRequest, db: Session = Depends(get_db)):
    now = _now()
    user = db.scalar(select(User).where(User.email == body.email))
    row = None
    if user is not None:
        row = db.scalar(
            select(AuthToken).where(
                AuthToken.user_id == user.id,
                AuthToken.kind == "code",
                AuthToken.expires_at > now,
            )
        )
    if row is None or row.attempts >= MAX_ATTEMPTS:
        raise HTTPException(status_code=400, detail=BAD_CODE)
    row.attempts += 1
    db.commit()
    if not hmac.compare_digest(row.token_hash, _code_hash(user.id, body.code.strip())):
        raise HTTPException(status_code=400, detail=BAD_CODE)

    db.execute(delete(AuthToken).where(AuthToken.user_id == user.id, AuthToken.kind == "code"))
    user.email_verified = True
    return _open_session(db, user)


@router.post("/auth/login", response_model=SessionOut)
def login(body: LoginRequest, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.email == body.email))
    if user is None or not check_password(body.password, user.password_hash):
        raise HTTPException(status_code=401, detail=BAD_LOGIN)
    if not user.email_verified:
        raise HTTPException(status_code=403, detail="Confirm your email first.")
    return _open_session(db, user)


@router.post("/auth/logout", status_code=204)
def logout(authorization: Optional[str] = Header(None), db: Session = Depends(get_db)):
    row = _session_row(authorization, db)
    if row is not None:
        db.delete(row)
        db.commit()


@router.get("/me", response_model=UserOut)
def get_me(user: User = Depends(current_user)):
    return user
