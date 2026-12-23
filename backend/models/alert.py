from sqlalchemy import Column, Integer, String, Text, DateTime, ForeignKey
from sqlalchemy.sql import func
from core.database import Base


class Alert(Base):
    """B1 — a detected change in a portal application status.

    One row per detected change (the scanner writes these; the UI's Alerts
    page + topbar badge read them). `read_at` null = unread.
    """
    __tablename__ = "alerts"

    id = Column(Integer, primary_key=True, index=True)
    application_id = Column(Integer, ForeignKey("applications.id"), nullable=True, index=True)
    portal = Column(String(50), nullable=False)
    job_title = Column(String(500), nullable=False)
    company = Column(String(255), nullable=True)
    old_status = Column(String(50), nullable=True)
    new_status = Column(String(50), nullable=False, index=True)
    portal_note = Column(Text, nullable=True)   # the portal's own words, verbatim
    created_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)
    read_at = Column(DateTime(timezone=True), nullable=True)
