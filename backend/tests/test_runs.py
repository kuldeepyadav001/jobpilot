"""A3 run-history tests: durable run lifecycle + list route + status fallback.

All tests use the throwaway SQLite session fixture; Ollama/browser are not
involved (we test the persistence layer, not the pipeline itself).
"""
from datetime import datetime, timedelta, timezone

from models.pipeline_run import PipelineRun
from scheduler.run_state import (
    create_run, finish_run_row, latest_run, mark_stale_runs_interrupted,
    reset_run,
)


def test_create_and_finish_run_success(session):
    run = create_run(session, trigger="manual")
    assert run.status == "running"
    assert run.finished_at is None

    stats = {"scraped_saved": 7, "scored": 7, "applied": 3, "needs_manual": 2}
    finish_run_row(session, run, "success", stats)

    session.expire_all()
    row = session.query(PipelineRun).filter(PipelineRun.id == run.id).one()
    assert row.status == "success"
    assert row.finished_at is not None
    assert row.stats == stats  # JSON round-trip
    assert row.error is None


def test_finish_run_error_records_error(session):
    run = create_run(session, trigger="scheduled")
    finish_run_row(session, run, "error", {"scored": 0}, error="BoomError: kaboom")
    session.expire_all()
    row = session.query(PipelineRun).filter(PipelineRun.id == run.id).one()
    assert row.status == "error"
    assert "kaboom" in row.error
    assert row.finished_at is not None


def test_mark_stale_runs_interrupted_only_touches_running(session):
    running = create_run(session, trigger="manual")
    done = create_run(session, trigger="scheduled")
    finish_run_row(session, done, "success", {})

    marked = mark_stale_runs_interrupted(session)
    assert marked == 1

    session.expire_all()
    r = session.query(PipelineRun).filter(PipelineRun.id == running.id).one()
    d = session.query(PipelineRun).filter(PipelineRun.id == done.id).one()
    assert r.status == "interrupted"
    assert "restarted" in (r.error or "")
    assert d.status == "success"  # untouched


def test_latest_run_ordering_and_empty(session):
    assert latest_run(session) is None

    old = create_run(session)
    finish_run_row(session, old, "success", {})
    new = create_run(session)
    finish_run_row(session, new, "error", {}, error="x")

    assert latest_run(session).id == new.id


def test_list_runs_route_pagination_and_filter(session):
    from api.routes.pipeline import list_runs

    base = datetime.now(timezone.utc) - timedelta(days=3)
    for i in range(4):
        run = create_run(session, trigger="manual" if i % 2 else "scheduled")
        run.started_at = base + timedelta(hours=i)
        session.commit()
        if i < 3:
            is_err = (i == 2)  # exactly one errored run
            finish_run_row(session, run, "error" if is_err else "success", {},
                           error="err" if is_err else None)
        session.commit()

    # Page 1: 2 per page, newest first.
    page1 = list_runs(page=1, page_size=2, status=None, db=session)
    assert page1.total == 4
    assert len(page1.runs) == 2
    assert page1.runs[0].id > page1.runs[1].id

    # Status filter.
    err = list_runs(page=1, page_size=10, status="error", db=session)
    assert err.total == 1
    assert err.runs[0].status == "error"
    assert err.runs[0].error == "err"

    # The newest run is still 'running' (i==3 was never finished).
    assert page1.runs[0].status == "running"


def test_pipeline_status_falls_back_to_last_persisted_run(session):
    """A fresh process (no in-memory run knowledge) reports the last DB run."""
    from api.routes.pipeline import pipeline_status

    reset_run(start=False)  # simulate a brand-new process
    run = create_run(session, trigger="scheduled")
    finish_run_row(session, run, "success", {"scored": 3})

    st = pipeline_status(db=session)
    assert st.running is False
    assert st.status == "success"
    assert "Last run success" in st.message
    assert st.completed_at is not None
