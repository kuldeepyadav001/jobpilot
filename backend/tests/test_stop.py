"""A4 tests: cooperative stop flag, live event feed, stop route, status fields."""
from scheduler.run_state import (
    get_events, log_event, request_stop, reset_run, set_step, should_stop,
)


def test_stop_flag_lifecycle():
    reset_run(start=False)
    assert should_stop() is False

    reset_run(start=True)          # new run: any stale stop request is cleared
    assert should_stop() is False

    request_stop()
    assert should_stop() is True

    # A fresh run starts clean again.
    reset_run(start=True)
    assert should_stop() is False

    reset_run(start=False)         # leave the module idle for other tests


def test_no_run_never_reports_stop():
    # should_stop() is only true while a run is ACTIVE.
    reset_run(start=False)
    request_stop()
    assert should_stop() is False
    reset_run(start=False)


def test_event_feed_records_and_bounds():
    reset_run(start=True)          # clears the feed + logs "started"
    for i in range(5):
        log_event(f"event {i}", "info")
    set_step("Scoring jobs…")      # step changes also become feed lines

    events = get_events(limit=100)
    msgs = [e["msg"] for e in events]
    assert "Pipeline run started." in msgs
    assert "event 4" in msgs
    assert "Scoring jobs…" in msgs
    assert events[-1]["msg"] == "Scoring jobs…"  # newest last (oldest first order)
    assert all(e["kind"] in ("info", "success", "warn", "error") for e in events)

    # Bounded: a flood can never grow the feed past its cap.
    for i in range(500):
        log_event(f"flood {i}")
    assert len(get_events(limit=1000)) <= 300
    assert get_events(limit=10)[-1]["msg"] == "flood 499"

    reset_run(start=False)


def test_stop_route_no_run():
    from api.routes.pipeline import stop_pipeline

    reset_run(start=False)
    out = stop_pipeline()
    assert out["status"] == "no_run"


def test_stop_route_while_running():
    from api.routes.pipeline import stop_pipeline

    reset_run(start=True)
    try:
        out = stop_pipeline()
        assert out["status"] == "stop_requested"
        assert should_stop() is True
        assert any("Stop requested" in e["msg"] for e in get_events(limit=5))
    finally:
        reset_run(start=False)


def test_status_includes_live_fields(session):
    from api.routes.pipeline import pipeline_status

    reset_run(start=True)
    try:
        log_event("Cover letter ready (1/3): Test Job", "info")
        request_stop()
        st = pipeline_status(db=session)
        assert st.running is True
        assert st.started_at is not None
        assert st.stop_requested is True
        assert any(e["msg"].startswith("Cover letter ready") for e in st.events)
        assert isinstance(st.apply_today, dict)
        assert st.apply_cap >= 0
    finally:
        reset_run(start=False)
