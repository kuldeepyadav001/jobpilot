import os
from datetime import date
from typing import Optional
from sqlalchemy.orm import Session
from sqlalchemy import func
from loguru import logger
from models.job import Job
from models.resume import Resume
from models.application import Application
from models.status_history import StatusHistory
from models.apply_log import ApplyLog
from engine.email_sender import send_job_application_email
from core.config import settings

# Daily real-apply cap per portal (config-driven so you can raise it to apply more).
MAX_DAILY_APPLIES = settings.daily_apply_cap


def log_status_change(db: Session, app_id: int, old: str, new: str, trigger_type: str = "auto"):
    history_entry = StatusHistory(
        application_id=app_id,
        old_status=old,
        new_status=new,
        trigger=trigger_type
    )
    db.add(history_entry)


def get_daily_apply_count(db: Session, portal: str) -> int:
    """Returns how many applications were sent to this portal today."""
    today = date.today()
    count = (
        db.query(func.count(ApplyLog.id))
        .filter(ApplyLog.portal == portal)
        .filter(ApplyLog.applied_date == today)
        .scalar()
    )
    return count or 0


def can_apply_today(db: Session, portal: str) -> bool:
    """Checks if we haven't exceeded the daily apply cap for this portal."""
    count = get_daily_apply_count(db, portal)
    if count >= MAX_DAILY_APPLIES:
        logger.warning(f"[Rate Limit] Daily cap reached for {portal}: {count}/{MAX_DAILY_APPLIES}")
        return False
    return True


def record_apply(db: Session, portal: str, job_id: int, method: str):
    """Logs an application to the daily rate limit tracker."""
    log_entry = ApplyLog(
        portal=portal,
        job_id=job_id,
        method=method,
        applied_date=date.today()
    )
    db.add(log_entry)


async def execute_job_application(
    db: Session,
    job_id: int,
    resume_id: int,
    cover_letter: str,
    method: str = "auto",  # auto / email / portal / manual
    recipient_email: Optional[str] = None
) -> Optional[Application]:
    """
    Core engine coordinator with smart routing and rate limiting.
    Async function that awaits browser actions cleanly.
    """
    job = db.query(Job).filter(Job.id == job_id).first()
    resume = db.query(Resume).filter(Resume.id == resume_id).first()

    if not job or not resume:
        logger.error(f"[Apply Service] Invalid Job ID ({job_id}) or Resume ID ({resume_id}).")
        return None

    if job.is_applied:
        logger.warning(f"[Apply Service] Job '{job.title}' already applied.")
        return None

    # --- RATE LIMIT CHECK ---
    if not can_apply_today(db, job.portal):
        logger.warning(f"[Apply Service] Skipping '{job.title}' — daily cap reached for {job.portal}.")
        return None

    # --- MANUAL APPLY: just flag it, don't actually apply (no browser) ---
    if method == "manual":
        new_app = Application(
            job_id=job.id,
            resume_id=resume.id,
            method="manual",
            status="needs_manual_action",
            cover_letter=cover_letter,
        )
        db.add(new_app)
        db.flush()
        job.is_applied = True
        log_status_change(db, new_app.id, "none", "needs_manual_action", "auto")
        # Manual flag is not a real submission — do NOT consume the daily budget.
        db.commit()
        logger.info(f"[Apply Service] Flagged for manual apply: '{job.title}'")
        return new_app

    # --- AUTO / PORTAL: run the browser step in ONE session (detect + apply) ---
    if method in ("auto", "portal"):
        from engine.apply import PlaywrightApplyEngine  # lazy: avoid importing Playwright otherwise
        engine = PlaywrightApplyEngine(headless=True)
        # B2: the chosen resume's file is what the Cutshort form engine uploads
        # (other portals ignore it).
        result = await engine.run_apply(
            job.url, job.portal, cover_letter, method=method,
            resume_file=resume.file_path if resume else None,
        )

        # Auto-detection may find a recruiter mailto on the page -> send it below.
        if result.status == "email" and result.email:
            recipient_email = result.email
            method = "email"
        else:
            final_status = result.status  # "applied" | "needs_manual_action"
            failure_reason = None if final_status == "applied" else result.reason
            new_app = Application(
                job_id=job.id,
                resume_id=resume.id,
                method=result.method or method,
                status=final_status,
                cover_letter=cover_letter,
                failure_reason=failure_reason,
                screenshot_path=result.screenshot_path,
            )
            db.add(new_app)
            db.flush()
            job.is_applied = final_status in ("applied", "needs_manual_action")
            log_status_change(db, new_app.id, "none", final_status, "auto")
            # Daily budget is consumed ONLY by a real submission.
            if final_status == "applied":
                record_apply(db, job.portal, job.id, result.method or method)
            db.commit()
            logger.info(f"[Apply Service] '{job.title}' -> {final_status} (reason={result.reason})")
            return new_app

    # --- EMAIL APPLY (explicit, or resolved from auto) ---
    from engine.browser_actions import REASON_NO_RECIPIENT, REASON_EMAIL_FAILED
    failure_reason = None
    if not recipient_email:
        logger.error("[Apply Service] No recipient email for email route.")
        final_status = "failed"
        failure_reason = REASON_NO_RECIPIENT
    else:
        success = send_job_application_email(
            to_email=recipient_email,
            subject=f"Application - {job.title}",
            body_text=cover_letter,
            resume_path=resume.file_path,
            resume_name=os.path.basename(resume.file_path)
        )
        final_status = "applied" if success else "failed"
        if not success:
            failure_reason = REASON_EMAIL_FAILED

    new_app = Application(
        job_id=job.id,
        resume_id=resume.id,
        method="email",
        status=final_status,
        cover_letter=cover_letter,
        failure_reason=failure_reason,
    )
    db.add(new_app)
    db.flush()
    job.is_applied = final_status == "applied"
    log_status_change(db, new_app.id, "none", final_status, "auto")
    if final_status == "applied":
        record_apply(db, job.portal, job.id, "email")
    db.commit()
    logger.info(f"[Apply Service] Email application for '{job.title}' -> {final_status}")
    return new_app