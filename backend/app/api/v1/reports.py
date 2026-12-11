"""Citizen reports of untended plots; only admins (city hall staff) can list them."""

import time
from collections import defaultdict, deque
from datetime import datetime
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.auth import optional_user, require_admin
from app.api.v1.risk import get_db
from app.models import Report, User

router = APIRouter(tags=["reports"])

# Anyone may report, so limit spam: at most MAX_REPORTS per client per window. Kept in memory
# (per backend process, reset on restart), which is enough to stop casual flooding.
MAX_REPORTS = 10
WINDOW_SECONDS = 3600
_recent: dict[str, deque] = defaultdict(deque)


def _client_key(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _check_rate_limit(key: str) -> None:
    now = time.monotonic()
    hits = _recent[key]
    while hits and now - hits[0] > WINDOW_SECONDS:
        hits.popleft()
    if len(hits) >= MAX_REPORTS:
        raise HTTPException(
            status_code=429, detail="Too many reports from this device. Try again later."
        )
    hits.append(now)


PlotType = Literal[
    "Abandoned plot", "Unmanaged field", "Roadside or rail edge", "Construction site"
]
ReportStatus = Literal["reported", "checked", "mowed"]


class ReportCreate(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    plot_type: PlotType
    notes: Optional[str] = Field(default=None, max_length=1000)


class StatusUpdate(BaseModel):
    status: ReportStatus


class ReportOut(BaseModel):
    id: int
    created_at: datetime
    lat: float
    lng: float
    plot_type: str
    notes: Optional[str]
    status: str
    reporter_email: Optional[str]


@router.post("/reports", status_code=201)
def create_report(
    body: ReportCreate,
    request: Request,
    user: Optional[User] = Depends(optional_user),
    db: Session = Depends(get_db),
):
    """Anyone can report a plot; a signed-in reporter is stored with it."""
    _check_rate_limit(_client_key(request))
    notes = body.notes.strip() if body.notes else None
    report = Report(
        lat=body.lat,
        lng=body.lng,
        plot_type=body.plot_type,
        notes=notes or None,
        reporter_id=user.id if user is not None else None,
    )
    db.add(report)
    db.commit()
    return {"id": report.id}


@router.get("/reports", response_model=list[ReportOut])
def list_reports(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    rows = db.execute(
        select(Report, User.email)
        .join(User, Report.reporter_id == User.id, isouter=True)
        .order_by(Report.created_at.desc(), Report.id.desc())
    ).all()
    return [
        ReportOut(
            id=report.id,
            created_at=report.created_at,
            lat=report.lat,
            lng=report.lng,
            plot_type=report.plot_type,
            notes=report.notes,
            status=report.status,
            reporter_email=email,
        )
        for report, email in rows
    ]


@router.patch("/reports/{report_id}")
def update_report_status(
    report_id: int,
    body: StatusUpdate,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    report = db.get(Report, report_id)
    if report is None:
        raise HTTPException(status_code=404, detail="Report not found.")
    report.status = body.status
    db.commit()
    return {"id": report.id, "status": report.status}
