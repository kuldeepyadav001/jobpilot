from sqlalchemy import Column, Integer, String, Text, DateTime, JSON
from sqlalchemy.sql import func
from core.database import Base


class PipelineRun(Base):
    """One persisted pipeline run (A3).

    The in-memory run-state (scheduler/run_state.py) only lives while this
    process runs — a restart mid-run lost all history. This table is the
    durable record: when each run happened, what it did (stats), how it ended
    (success / error / interrupted) and why (error).
    """
    __tablename__ = "pipeline_runs"

    id = Column(Integer, primary_key=True, index=True)
    trigger = Column(String(20), default="manual", index=True)  # manual | scheduled
    status = Column(String(20), default="running", index=True)  # running | success | error | interrupted
    started_at = Column(DateTime(timezone=True), server_default=func.now())
    finished_at = Column(DateTime(timezone=True), nullable=True)
    # Last step label the pipeline reported (e.g. "Scraping 4/12: python").
    last_step = Column(String(255), nullable=True)
    # What the run did: {scraped_saved, scraped_enriched, embedded_jobs,
    # embedded_resumes, duplicates_merged, rescored, scored, applied,
    # needs_manual, apply_attempted, apply_skipped, emails, ...}
    stats = Column(JSON, nullable=True)
    error = Column(Text, nullable=True)
