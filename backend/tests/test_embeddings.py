"""A2 semantic-layer tests: near-duplicate merging + graceful degradation.

Ollama is pointed at an unreachable port by conftest (http://127.0.0.1:1), so
the "embeddings unavailable" path is exercised for real: the pipeline step must
never raise and must degrade to lexical-only.
"""
import asyncio
from datetime import datetime, timedelta, timezone

from core.config import settings
from engine.embeddings import mark_duplicates, prepare_semantic_layer
from models.company import Company
from models.job import Job
from models.resume import Resume


def _company(db, name="ACME Corp"):
    c = Company(name=name)
    db.add(c)
    db.flush()
    return c


def _job(db, title, description="Python backend development with FastAPI.",
         job_type="job", embedding=None, url=None, scraped_at=None):
    j = Job(
        portal="internshala",
        title=title,
        company_id=_company(db).id,
        location="remote",
        description=description,
        job_type=job_type,
        url=url or f"https://example.com/jobs/{len(db.query(Job).all())}-{title[:20]}",
        embedding=embedding,
        scraped_at=scraped_at or datetime.now(timezone.utc),
    )
    db.add(j)
    return j


def test_mark_duplicates_flags_near_repost(session):
    a = _job(session, "Python Developer", embedding=[1.0, 0.0])
    session.commit()
    # Same role reposted, vector almost identical (cosine ~0.9999).
    b = _job(session, "Python Developer (URGENT)", embedding=[0.9999, 0.001])
    session.commit()
    flagged = mark_duplicates(session, [b])
    assert flagged == 1
    assert b.duplicate_of == a.id


def test_mark_duplicates_ignores_unrelated_jobs(session):
    a = _job(session, "Python Developer", embedding=[1.0, 0.0])
    session.commit()
    b = _job(session, "UI/UX Designer", embedding=[0.0, 1.0])
    session.commit()
    flagged = mark_duplicates(session, [b])
    assert flagged == 0
    assert b.duplicate_of is None


def test_mark_duplicates_respects_job_type(session):
    # Identical vectors but different sections (internship vs job) must NOT merge.
    a = _job(session, "Data Analyst", job_type="job", embedding=[1.0, 0.0])
    session.commit()
    b = _job(session, "Data Analyst", job_type="internship", embedding=[1.0, 0.0])
    session.commit()
    assert mark_duplicates(session, [b]) == 0
    assert b.duplicate_of is None


def test_mark_duplicates_prefers_older_canonical(session):
    # The repost (newer) points at the original (older), never the reverse.
    older = _job(session, "Backend Dev", embedding=[1.0, 0.0],
                 scraped_at=datetime.now(timezone.utc) - timedelta(days=3))
    session.commit()
    newer = _job(session, "Backend Developer", embedding=[0.999, 0.01],
                 scraped_at=datetime.now(timezone.utc))
    session.commit()
    mark_duplicates(session, [newer])
    assert newer.duplicate_of == older.id


def test_mark_duplicates_skips_outside_window(session):
    # A matching job older than duplicate_window_days is out of scope.
    old = _job(session, "Backend Dev", embedding=[1.0, 0.0],
               scraped_at=datetime.now(timezone.utc) - timedelta(days=settings.duplicate_window_days + 10))
    session.commit()
    new = _job(session, "Backend Dev", embedding=[1.0, 0.0])
    session.commit()
    assert mark_duplicates(session, [new]) == 0


def test_prepare_semantic_layer_degrades_when_ollama_down(session):
    # No reachable Ollama: nothing embeds, nothing duplicates, NOTHING raises,
    # and the step reports all zeros so the pipeline continues on lexical.
    _job(session, "New unscored job")
    r = Resume(name="Resume", file_path="/tmp/x.pdf", file_type="pdf",
               tags=["python"], parsed_text="Python developer with FastAPI.", is_active=True)
    session.add(r)
    session.commit()

    stats = asyncio.run(prepare_semantic_layer(session))
    assert stats == {"resumes": 0, "jobs": 0, "duplicates": 0, "rescore_needed": 0}


def test_embedding_column_roundtrip(session):
    # The ARRAY/JSON-variant column stores and returns a plain float list.
    vec = [0.1, 0.2, 0.3]
    j = _job(session, "Vector Job", embedding=vec)
    session.commit()
    session.expire_all()
    from_db = session.query(Job).filter(Job.title == "Vector Job").one()
    assert list(from_db.embedding) == vec
