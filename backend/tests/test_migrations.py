"""Migration-content test.

Runs `alembic upgrade head` against a fresh temp SQLite DB (in a subprocess so
`core.config` reads the injected env), then asserts the expected final schema.
This guards against migration drift — the repo must always tell the DB's true history.
"""
import os
import subprocess
import sqlite3
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parent.parent


def _run_alembic(db_path: Path) -> None:
    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite:///{db_path}"
    env["SECRET_KEY"] = "migration-test-secret"
    env["ENVIRONMENT"] = "development"
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(BACKEND_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, f"alembic failed:\n{result.stdout}\n{result.stderr}"


def test_upgrade_head_creates_expected_schema(tmp_path):
    db_path = tmp_path / "mig.db"
    _run_alembic(db_path)

    conn = sqlite3.connect(db_path)
    try:
        # All core tables present (A3 added pipeline_runs)
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {"jobs", "applications", "resumes", "responses", "companies",
                "status_history", "analytics_snapshot", "apply_log", "pipeline_runs",
                "alerts", "qa_answers"}.issubset(tables)

        # B1: user-facing status-change notifications
        alert_cols = {r[1] for r in conn.execute("PRAGMA table_info(alerts)")}
        assert {"portal", "job_title", "company", "old_status", "new_status",
                "portal_note", "read_at"}.issubset(alert_cols)

        # A3: durable run-history columns
        run_cols = {r[1] for r in conn.execute("PRAGMA table_info(pipeline_runs)")}
        assert {"trigger", "status", "started_at", "finished_at", "last_step", "stats", "error"}.issubset(run_cols)

        # The new message_id dedupe column must exist on responses
        resp_cols = {r[1] for r in conn.execute("PRAGMA table_info(responses)")}
        assert "message_id" in resp_cols

        # The job_type (job vs internship) column must exist on jobs
        job_cols = {r[1] for r in conn.execute("PRAGMA table_info(jobs)")}
        assert "job_type" in job_cols

        # A1: why-a-apply-failed reason + screenshot on applications
        app_cols = {r[1] for r in conn.execute("PRAGMA table_info(applications)")}
        assert {"failure_reason", "screenshot_path"}.issubset(app_cols)

        # A2: embedding vectors + near-duplicate flag
        assert "embedding" in job_cols
        assert "duplicate_of" in job_cols
        resume_cols = {r[1] for r in conn.execute("PRAGMA table_info(resumes)")}
        assert "embedding" in resume_cols

        # Alembic version recorded at head
        version = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        # B2: screener Q&A bank
        qa_cols = {r[1] for r in conn.execute("PRAGMA table_info(qa_answers)")}
        assert {"question", "question_key", "answer"}.issubset(qa_cols)

        assert version == "f5a6b7c8d9e0"
    finally:
        conn.close()
