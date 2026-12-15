import asyncio
import threading
import time
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session
from api.schemas import PipelineResponse, RunListResponse, RunOut
from core.database import get_db
from models.pipeline_run import PipelineRun
from scheduler.jobs import run_daily_automation_pipeline
from scheduler.run_state import (
    reset_run, finish_run, get_run_state,
    latest_run,
)

router = APIRouter(prefix="/pipeline", tags=["Pipeline"])

# In-memory, single-run tracker for the manual pipeline trigger shared with the
# scheduler (see scheduler/run_state.py). Includes the current step + a heartbeat
# so the UI shows live progress while the slow scrape/enrich step runs.
_run_lock = threading.Lock()


class RunStatus(BaseModel):
    running: bool
    status: str
    message: str
    step: str | None = None
    last_activity_at: float | None = None
    # Stable identity of the last FINISHED run (epoch secs). Lets the UI log a
    # terminal line exactly once per run instead of once per poll.
    completed_at: float | None = None


async def _background_run():
    try:
        # Manual trigger => apply=True => the full cycle INCLUDING applications runs.
        await run_daily_automation_pipeline(apply=True)
        finish_run("success", "Pipeline cycle completed.")
    except Exception as e:
        finish_run("error", str(e))


@router.post("/run", response_model=PipelineResponse)
async def trigger_pipeline():
    with _run_lock:
        if get_run_state()["running"]:
            raise HTTPException(409, "A pipeline run is already in progress.")

        reset_run(start=True)

        # Fire-and-forget on the event loop so the HTTP request returns immediately.
        asyncio.create_task(_background_run())

    return PipelineResponse(status="started", message="Pipeline cycle started in background.")


def status_payload() -> dict:
    """The pipeline run-state, augmented with a stale-detection heartbeat."""
    st = get_run_state()
    # Mark a run as stalled if we haven't heard from it in 10 minutes (it may be
    # hung on a slow network call, not silently making progress).
    if st["running"] and st.get("last_activity_at"):
        if time.time() - st["last_activity_at"] > 600:
            st["message"] = st["message"] + " (no update in 10 min — possibly stalled)"
    return st


@router.get("/status", response_model=RunStatus)
def pipeline_status(db: Session = Depends(get_db)):
    """Live run-state. When this process has no run knowledge (fresh start),
    fall back to the LAST persisted run (A3) so a restart no longer blanks the
    'last run' info — and its completed_at still lets the Settings page log a
    terminal line exactly once."""
    st = status_payload()
    if not st["running"] and not st.get("started_at"):
        last = latest_run(db)
        if last is not None and last.status in ("success", "error", "interrupted"):
            when = last.finished_at.strftime("%Y-%m-%d %H:%M") if last.finished_at else "?"
            msg = f"Last run {last.status} ({when})"
            if last.error:
                msg += f" — {last.error[:200]}"
            st = {
                **st,
                "status": last.status,
                "message": msg,
                "completed_at": last.finished_at.timestamp() if last.finished_at else None,
            }
    return RunStatus(
        running=st["running"],
        status=st["status"],
        message=st["message"],
        step=st.get("step"),
        last_activity_at=st.get("last_activity_at"),
        completed_at=st.get("completed_at"),
    )


@router.get("/runs", response_model=RunListResponse)
def list_runs(
    page: int = Query(1, ge=1),
    page_size: int = Query(15, ge=1, le=100),
    status: str = Query(None),
    db: Session = Depends(get_db),
):
    """Pipeline Run History (A3): durable record of every run, newest first.
    Survives restarts; 'running' rows from a crashed process are marked
    'interrupted' at startup."""
    query = db.query(PipelineRun)
    if status:
        query = query.filter(PipelineRun.status == status)
    total = query.count()
    runs = (
        query.order_by(PipelineRun.started_at.desc(), PipelineRun.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    return RunListResponse(
        total=total,
        page=page,
        page_size=page_size,
        runs=[RunOut.model_validate(r) for r in runs],
    )
