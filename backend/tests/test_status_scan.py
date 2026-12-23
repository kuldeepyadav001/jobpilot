"""B1 tests: auto status scanner — mapping, move rules, token matching,
reconcile (DB), alerts API, and the orchestrator's no-cookie no-op path."""
import pytest

from engine.status_mapping import (
    extract_job_token, map_portal_status, should_update,
)
import engine.status_scan as ss


# --- portal status mapping ---------------------------------------------------

def test_map_internshala_statuses():
    assert map_portal_status("internshala", "Applied")[0] == "applied"
    assert map_portal_status("internshala", "Seen")[0] == "viewed"
    assert map_portal_status("internshala", "Shortlisted")[0] == "responded"
    assert map_portal_status("internshala", "Interview scheduled")[0] == "interview"
    assert map_portal_status("internshala", "Selected")[0] == "offer"
    assert map_portal_status("internshala", "Rejected")[0] == "rejected"
    assert map_portal_status("internshala", "Something We Don't Know")[0] is None


def test_map_naukri_statuses():
    assert map_portal_status("naukri", "Applied")[0] == "applied"
    assert map_portal_status("naukri", "Application Sent")[0] == "applied"
    assert map_portal_status("naukri", "Application Viewed")[0] == "viewed"
    assert map_portal_status("naukri", "Resume Viewed")[0] == "viewed"
    assert map_portal_status("naukri", "Shortlisted")[0] == "responded"
    # 'Not Shortlisted' must win over 'Shortlisted'
    assert map_portal_status("naukri", "Not Shortlisted")[0] == "rejected"
    assert map_portal_status("naukri", "Contacted by Email")[0] == "responded"
    assert map_portal_status("naukri", "Job Closed")[0] == "rejected"


# --- move rules ---------------------------------------------------------------

def test_should_update_forward_only_within_stages():
    assert should_update("applied", "viewed")
    assert should_update("applied", "responded")
    assert should_update("viewed", "interview")
    assert should_update("interview", "offer")
    assert not should_update("interview", "viewed")     # no backward moves
    assert not should_update("responded", "applied")
    assert not should_update("rejected", "rejected")    # no-op
    assert not should_update("applied", None)           # unrecognized never moves


def test_should_update_rejected_is_portal_truth():
    assert should_update("applied", "rejected")
    assert should_update("interview", "rejected")
    assert should_update("viewed", "rejected")
    assert not should_update("offer", "rejected")       # a real offer stands
    assert not should_update("offer", "interview")      # offer is terminal happy


def test_should_update_protects_manual_states():
    # needs_manual_action (A1 recaptcha/failed apply) & pending & failed only
    # yield to decisive portal signals (responded-or-better, offer, rejected).
    assert not should_update("needs_manual_action", "viewed")
    assert should_update("needs_manual_action", "responded")
    assert should_update("needs_manual_action", "offer")
    assert should_update("needs_manual_action", "rejected")
    assert not should_update("pending", "applied")
    assert not should_update("failed", "viewed")
    assert should_update("failed", "interview")


# --- job token extraction ------------------------------------------------------

def test_extract_job_token_internshala():
    assert extract_job_token(
        "internshala",
        "https://internshala.com/internships/python-internship-abc-12345.html"
    ) == "python-internship-abc-12345"
    assert extract_job_token(
        "internshala",
        "https://internshala.com/jobs/data-analyst-xyz-999.html?ref=home"
    ) == "data-analyst-xyz-999"


def test_extract_job_token_naukri():
    assert extract_job_token(
        "naukri",
        "https://www.naukri.com/jobdetails/python-developer-260720000212100"
        "?src=appliedjobs&nid=260720000212100"
    ) == "260720000212100"
    # no nid -> the /jobdetails/<slug> token
    assert extract_job_token(
        "naukri", "https://www.naukri.com/jobdetails/python-developer-abc"
    ) == "python-developer-abc"


# --- reconcile (DB) -------------------------------------------------------------

def _make_application(session, portal, job_url, title, status):
    from models.company import Company
    from models.job import Job
    from models.application import Application
    from models.resume import Resume

    comp = Company(name="Acme Corp")
    session.add(comp)
    session.flush()
    job = Job(portal=portal, title=title, company_id=comp.id, url=job_url)
    session.add(job)
    session.flush()
    resume = Resume(name="Backend Resume", file_path="/tmp/r.pdf", file_type="pdf")
    session.add(resume)
    session.flush()
    app = Application(job_id=job.id, resume_id=resume.id, method="portal", status=status)
    session.add(app)
    session.commit()
    return app, job


def test_reconcile_updates_status_and_writes_alert(session):
    from models.alert import Alert
    from models.status_history import StatusHistory

    url = "https://internshala.com/internships/python-internship-abc-12345.html"
    app, job = _make_application(session, "internshala", url, "Python Intern", "applied")
    rows = [{
        "title": "Python Intern",
        "href": url,
        "text": "Python Intern | Acme Corp | Applied on 12 Jul 2026 | Seen",
    }]

    updated, alerts, unmatched = ss.reconcile(session, "internshala", rows, [app], {job.id: job})
    assert (updated, alerts, unmatched) == (1, 1, 0)

    session.refresh(app)
    assert app.status == "viewed"

    a = session.query(Alert).one()
    assert a.application_id == app.id
    assert a.portal == "internshala"
    assert (a.old_status, a.new_status) == ("applied", "viewed")
    assert a.portal_note == "seen"
    assert a.company == "Acme Corp"

    h = session.query(StatusHistory).one()
    assert (h.application_id, h.old_status, h.new_status, h.trigger) == (
        app.id, "applied", "viewed", "auto")


def test_reconcile_noop_when_status_unchanged(session):
    from models.alert import Alert

    url = "https://internshala.com/internships/python-internship-abc-12345.html"
    app, job = _make_application(session, "internshala", url, "Python Intern", "applied")
    rows = [{"title": "Python Intern", "href": url, "text": "Python Intern | Applied"}]

    updated, alerts, unmatched = ss.reconcile(session, "internshala", rows, [app], {job.id: job})
    assert (updated, alerts, unmatched) == (0, 0, 0)
    assert session.query(Alert).count() == 0


def test_reconcile_does_not_move_backward(session):
    url = "https://internshala.com/internships/python-internship-abc-12345.html"
    app, job = _make_application(session, "internshala", url, "Python Intern", "interview")
    rows = [{"title": "Python Intern", "href": url, "text": "Python Intern | Seen"}]

    updated, alerts, unmatched = ss.reconcile(session, "internshala", rows, [app], {job.id: job})
    assert (updated, alerts, unmatched) == (0, 0, 0)
    session.refresh(app)
    assert app.status == "interview"


def test_reconcile_ignores_unmatched_rows(session):
    url = "https://internshala.com/internships/python-internship-abc-12345.html"
    app, job = _make_application(session, "internshala", url, "Python Intern", "applied")
    rows = [{
        "title": "Java Developer",
        "href": "https://internshala.com/jobs/java-developer-other-777.html",
        "text": "Java Developer | Other Co | Shortlisted",
    }]

    updated, alerts, unmatched = ss.reconcile(session, "internshala", rows, [app], {job.id: job})
    assert (updated, alerts, unmatched) == (0, 0, 1)


def test_reconcile_title_fallback_match(session):
    """When the portal row's href doesn't carry a matchable token, a
    normalized-title match still reconciles."""
    url = "https://internshala.com/internships/python-internship-abc-12345.html"
    app, job = _make_application(session, "internshala", url, "Python  Intern", "applied")
    rows = [{
        "title": "Python Intern",  # different spacing
        "href": "https://internshala.com/some-other-link.html",
        "text": "Python Intern | Shortlisted",
    }]

    updated, alerts, unmatched = ss.reconcile(session, "internshala", rows, [app], {job.id: job})
    assert (updated, alerts, unmatched) == (1, 1, 0)
    session.refresh(app)
    assert app.status == "responded"


# --- alerts API ------------------------------------------------------------------

def test_alerts_api_routes(session):
    from models.alert import Alert
    from api.routes.alerts import list_alerts, unread_count, mark_read, mark_all_read

    a1 = Alert(portal="internshala", job_title="Python Intern", new_status="viewed")
    a2 = Alert(portal="naukri", job_title="Data Analyst", new_status="rejected")
    session.add_all([a1, a2])
    session.commit()

    # NB: called directly (not through FastAPI), so the `limit=Query(...)`
    # default is a descriptor, not a value — pass it explicitly.
    assert len(list_alerts(limit=50, db=session)) == 2
    assert unread_count(db=session) == {"unread": 2}

    mark_read(a1.id, db=session)
    assert unread_count(db=session) == {"unread": 1}

    mark_all_read(db=session)
    assert unread_count(db=session) == {"unread": 0}
    assert list_alerts(limit=50, unread_only=True, db=session) == []


# --- orchestrator (no cookies -> clean no-op) --------------------------------------

@pytest.mark.asyncio
async def test_status_scan_noop_without_cookies(engine, monkeypatch):
    """With no applications and no portal cookies the scan must finish
    cleanly (success, 0 checked) and leave the run-state idle."""
    from sqlalchemy.orm import sessionmaker
    from scheduler.run_state import get_run_state

    monkeypatch.setattr(ss, "SessionLocal", sessionmaker(bind=engine))
    monkeypatch.delenv("INTERNSHALA_COOKIE", raising=False)
    monkeypatch.delenv("NAUKRI_COOKIE", raising=False)

    stats = await ss.run_status_scan(trigger="manual")
    assert stats["checked"] == 0
    assert stats["updated"] == 0

    st = get_run_state()
    assert st["running"] is False
    assert st["kind"] == "status_scan"
    assert st["status"] == "success"
