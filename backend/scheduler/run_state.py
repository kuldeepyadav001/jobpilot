"""Pipeline run-state: in-memory (live) + database (durable history).

The in-memory dict lets the pipeline publish the current step + a heartbeat so
the UI shows live progress. A single user, local tool: a dict is enough for
that. A2/A3 added the DURABLE half — every run is also recorded in the
`pipeline_runs` table (models/pipeline_run.py), so history survives restarts
and the Run History page has something to show.
"""
import threading
import time
from collections import deque
from datetime import datetime, timezone
from typing import Dict, List, Optional

from loguru import logger
from sqlalchemy.orm import Session

from models.pipeline_run import PipelineRun

_run_lock = threading.Lock()
_state = {
    "running": False,
    "status": "idle",           # idle | running | success | error
    "kind": "pipeline",         # B1: what the active run IS — pipeline | status_scan
    "message": "No run yet.",
    "step": None,               # e.g. "Scraping keyword 3/10", "Scoring", "Applying"
    "started_at": None,
    "last_activity_at": None,
    "completed_at": None,
    "stop_requested": False,    # A4: cooperative cancel — checked between jobs
}

# A4 live activity feed: a bounded in-memory log of what the run is doing,
# per job (letters, apply outcomes with reason, scrape progress). Shown live in
# the Run Panel. Bounded so a long run can never grow memory.
_MAX_EVENTS = 300
_events: deque = deque(maxlen=_MAX_EVENTS)
_events_lock = threading.Lock()


def log_event(message: str, kind: str = "info") -> None:
    """Appends one line to the live feed. kind: info | success | warn | error."""
    with _events_lock:
        _events.append({"at": time.time(), "msg": message, "kind": kind})


def get_events(limit: int = 100) -> List[dict]:
    """Newest `limit` events, oldest first (the UI reverses for display)."""
    with _events_lock:
        items = list(_events)
        return items[-max(1, limit):]


def request_stop() -> None:
    """User asked for the current run to stop at the next safe point."""
    with _run_lock:
        _state["stop_requested"] = True


def should_stop() -> bool:
    """True only while a run is active AND a stop was requested."""
    with _run_lock:
        return _state["running"] and _state["stop_requested"]


def reset_run(start: bool, kind: str = "pipeline") -> None:
    with _run_lock:
        _state["running"] = start
        _state["kind"] = kind
        _state["status"] = "running" if start else "idle"
        _state["message"] = ("Pipeline cycle started." if kind == "pipeline"
                             else "Status scan started.") if start else "No run yet."
        _state["step"] = None
        _state["started_at"] = time.time() if start else None
        _state["last_activity_at"] = time.time() if start else None
        _state["completed_at"] = None
        _state["stop_requested"] = False
    if start:
        # Fresh feed for the new run (also clears any stale stop request).
        with _events_lock:
            _events.clear()
        log_event("Pipeline run started.", "info")


def set_step(step: str) -> None:
    with _run_lock:
        _state["step"] = step
        _state["last_activity_at"] = time.time()
        _state["message"] = step
    log_event(step, "info")


def heartbeat() -> None:
    with _run_lock:
        _state["last_activity_at"] = time.time()


def finish_run(status: str, message: str) -> None:
    with _run_lock:
        _state["running"] = False
        _state["status"] = status
        _state["message"] = message
        _state["completed_at"] = time.time()


def get_run_state() -> dict:
    with _run_lock:
        return dict(_state)


# --- Durable run history (pipeline_runs table) --------------------------------

def create_run(db: Session, trigger: str = "manual") -> PipelineRun:
    """Opens a new run record (status='running'). Returns the row; the caller
    keeps it and passes it to finish_run_row when the cycle ends."""
    run = PipelineRun(trigger=trigger, status="running")
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


def touch_run_step(db: Session, run: PipelineRun, step: str) -> None:
    """Persists the latest step label. Cheap (one small UPDATE); callers may
    throttle it — the pipeline does so every ~10s."""
    try:
        run.last_step = step
        db.commit()
    except Exception:
        db.rollback()


def finish_run_row(db: Session, run: PipelineRun, status: str,
                   stats: Optional[Dict] = None, error: Optional[str] = None) -> None:
    """Marks the run finished. Never raises — if even this write fails, the
    pipeline still completed its work; we just log it."""
    try:
        run.status = status
        run.stats = stats
        run.error = error
        run.finished_at = datetime.now(timezone.utc)
        db.commit()
    except Exception as e:
        db.rollback()
        logger.error(f"[RunLog] Could not persist run finish ({status}): {e}")


def mark_stale_runs_interrupted(db: Session) -> int:
    """Startup housekeeping: any row still 'running' belongs to a process that
    died mid-run (no run can be live in a fresh process — the scheduler's first
    fire is a full interval away). Marks them 'interrupted' so history is
    honest. Returns how many were marked."""
    stale = db.query(PipelineRun).filter(PipelineRun.status == "running").all()
    for run in stale:
        run.status = "interrupted"
        run.finished_at = datetime.now(timezone.utc)
        run.error = "Interrupted — the app restarted while this run was in progress."
    if stale:
        db.commit()
        logger.info(f"[RunLog] Marked {len(stale)} stale run(s) as interrupted (restart mid-run).")
    return len(stale)


def latest_run(db: Session) -> Optional[PipelineRun]:
    return (
        db.query(PipelineRun)
        .order_by(PipelineRun.started_at.desc(), PipelineRun.id.desc())
        .first()
    )
