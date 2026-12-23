"""B1 — Alerts: user-facing notifications of portal status changes.

The status scanner writes an Alert row whenever a Kanban card moves due to a
portal reading; these routes serve the Alerts page + the topbar badge.
"""
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session

from core.database import get_db
from models.alert import Alert

router = APIRouter(prefix="/alerts", tags=["Alerts"])


class AlertOut(BaseModel):
    id: int
    application_id: Optional[int]
    portal: str
    job_title: str
    company: Optional[str] = None
    old_status: Optional[str] = None
    new_status: str
    portal_note: Optional[str] = None
    created_at: datetime
    read_at: Optional[datetime] = None

    class Config:
        from_attributes = True


@router.get("", response_model=List[AlertOut])
def list_alerts(limit: int = Query(50, le=200),
                unread_only: bool = False,
                db: Session = Depends(get_db)):
    q = db.query(Alert).order_by(Alert.created_at.desc(), Alert.id.desc())
    if unread_only:
        q = q.filter(Alert.read_at.is_(None))
    return q.limit(limit).all()


@router.get("/count")
def unread_count(db: Session = Depends(get_db)):
    n = db.query(func.count(Alert.id)).filter(Alert.read_at.is_(None)).scalar() or 0
    return {"unread": int(n)}


@router.post("/{alert_id}/read")
def mark_read(alert_id: int, db: Session = Depends(get_db)):
    alert = db.get(Alert, alert_id)
    if not alert:
        raise HTTPException(404, "Alert not found.")
    if not alert.read_at:
        alert.read_at = datetime.now(timezone.utc)
        db.commit()
    return {"ok": True, "id": alert.id}


@router.post("/read-all")
def mark_all_read(db: Session = Depends(get_db)):
    now = datetime.now(timezone.utc)
    n = (
        db.query(Alert)
        .filter(Alert.read_at.is_(None))
        .update({Alert.read_at: now}, synchronize_session=False)
    )
    db.commit()
    return {"ok": True, "marked": int(n or 0)}
