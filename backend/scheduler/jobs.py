import asyncio
import time
from datetime import date
from sqlalchemy.orm import Session
from loguru import logger
from core.database import SessionLocal
from core.config import settings
from scrapers.service import run_all_scrapers, _is_internships_only
from engine.service import score_unmatched_jobs, rescore_scored_jobs
from engine.matcher import select_best_resume
from engine.embeddings import prepare_semantic_layer
from engine.application_service import execute_job_application
from engine.email_tracker import scan_inbox
from ai.cover_letter import generate_tailored_cover_letter
from models.job import Job
from models.resume import Resume
from models.company import Company
from models.analytics import AnalyticsSnapshot
from engine.application_service import can_apply_today
from scheduler.run_state import (
    set_step, heartbeat, finish_run, reset_run,
    create_run, touch_run_step, finish_run_row,
    log_event, should_stop,
)

def select_apply_targets(db: Session, threshold: int, target_count: int, min_salary: int = 0) -> list[Job]:
    """Returns the top-N non-applied, non-blacklisted, scored jobs for applying.

    Selection is TOP-N by match score (robust while the score scale is
    uncalibrated). `threshold` acts as an optional soft floor: if > 0, jobs scoring
    below it are excluded; if 0, the floor is disabled.

    PAY PREFERENCE (min_salary > 0):
      - Jobs with a KNOWN salary_min below min_salary are excluded.
      - Jobs with UNKNOWN salary are kept (can't judge pay), but are ranked after
        jobs with a known salary so the better offers surface first.
    """
    q = (
        db.query(Job)
        .filter(Job.is_applied == False)
        .filter(Job.is_blacklisted == False)
        .filter(Job.match_score.isnot(None))
        .filter(Job.duplicate_of.is_(None))  # never auto-apply to a repost (A2 dedup)
    )
    if threshold > 0:
        q = q.filter(Job.match_score >= threshold)

    jobs = list(q.all())

    if min_salary > 0:
        known_low = [j for j in jobs if j.salary_min is not None and j.salary_min < min_salary]
        # Exclude only jobs we KNOW pay below the preferred amount.
        jobs = [j for j in jobs if not (j.salary_min is not None and j.salary_min < min_salary)]
        # Sort: known-salary (highest first) then unknown-salary, then by score.
        jobs.sort(key=lambda j: (j.salary_min is not None, j.salary_min or 0, j.match_score or 0), reverse=True)
        logger.info(f"[Pipeline] Pay preference: excluded {len(known_low)} jobs below MIN_SALARY={min_salary}.")
    else:
        jobs.sort(key=lambda j: j.match_score or 0, reverse=True)

    return jobs[: max(1, target_count)]


async def _run_apply_step(db: Session) -> dict:
    """Selects qualified, non-applied, non-blacklisted jobs and applies to each
    using the best-matching resume. Respects the daily per-portal rate cap.

    Runs in TWO SEQUENTIAL PASSES so the LLM and the browser are NEVER both in RAM
    at once (critical for low-memory machines):
      PASS A — "prepare letters": pick the best resume per job and generate its
               cover letter (LLM only; no browser running). Letters cached in memory.
      PASS B — "apply": fill + submit each cached letter (browser only; no LLM).
    """
    active_resumes = db.query(Resume).filter(Resume.is_active == True).all()
    if not active_resumes:
        logger.warning("[Pipeline] Apply step skipped: No active resume found.")
        return

    qualified_jobs = select_apply_targets(
        db, settings.match_score_threshold, settings.apply_target_count, settings.min_salary,
    )
    logger.info(f"[Pipeline] Found {len(qualified_jobs)} qualified jobs with {len(active_resumes)} active resume(s) "
                f"(target={settings.apply_target_count}, floor={settings.match_score_threshold}, "
                f"min_salary={settings.min_salary}).")

    # ---- PASS A: pick best resume + generate cover letters (LLM only, no browser) ----
    # DRY-RUN: no LLM letters. A dry run exists to preview the FLOW (navigate,
    # stop before submit, screenshot) — spending minutes loading the LLM to write
    # letters that will never be sent just heats the machine for nothing.
    dry_run = settings.apply_mode == "dry_run"
    dry_letter = "Dry run — cover letter skipped. Set APPLY_MODE=real to generate and send real letters."
    if dry_run:
        log_event("Dry run: skipping cover-letter generation (no LLM load).", "info")

    prepared = []  # list of (job, best_resume, cover_letter, best_score)
    for job in qualified_jobs:
        if should_stop():
            log_event(f"Stopped by user after {len(prepared)} cover letter(s).", "warn")
            break
        if not can_apply_today(db, job.portal):
            logger.info(f"[Pipeline] Daily cap already reached for {job.portal} — skipping letter "
                        f"for '{job.title}'.")
            continue
        # Pick the single BEST resume for THIS job (auto-pick best resume).
        # Same inputs as the scoring step (title, job_type, embedding) so the
        # pick matches the stored match_score.
        jd_text = f"{job.title} {job.description or ''}"
        best_resume, best_score = select_best_resume(
            jd_text, active_resumes, title=job.title or "", job_type=job.job_type or "job",
            job_embedding=job.embedding,
        )
        if best_resume is None:
            logger.warning(f"[Pipeline] No best resume could be selected for '{job.title}'. Skipping.")
            continue
        if dry_run:
            cover_letter = dry_letter
        else:
            heartbeat()
            set_step(f"Writing cover letter ({len(prepared) + 1}/{len(qualified_jobs)}): {job.title}")
            cover_letter = await generate_cover_letter_for_job(db, job, best_resume)
        log_event(f"Cover letter ready ({len(prepared) + 1}/{len(qualified_jobs)}): {job.title}", "info")
        prepared.append((job, best_resume, cover_letter, best_score))
    logger.info(f"[Pipeline] Prepared {len(prepared)} cover letter(s) — LLM done, browser not yet loaded.")

    # ---- PASS B: apply each cached letter (browser only, no LLM) ----
    apply_stats = {"attempted": 0, "applied": 0, "needs_manual": 0, "failed": 0}
    for job, best_resume, cover_letter, best_score in prepared:
        if should_stop():
            log_event(f"Stopped by user after {apply_stats['attempted']} application(s).", "warn")
            break
        # Re-check the daily cap HERE (authoritative, right before applying) in case
        # earlier applications this run already filled this portal's quota.
        if not can_apply_today(db, job.portal):
            logger.info(f"[Pipeline] Daily cap reached for {job.portal}. Skipping '{job.title}' "
                        f"(other portals can still apply).")
            continue

        logger.info(f"[Pipeline] Applying to: '{job.title}' (Match: {job.match_score}%) "
                    f"| Best resume: '{best_resume.name}' (score {best_score:.2f})")
        # Time-box each application so one hung browser/page (bad cookie, infinite
        # reCAPTCHA, slow portal) can never stall the whole pipeline.
        # Heartbeat + per-job step so the UI's stale-run detector (10 min) and
        # the session log track progress through a long apply pass.
        apply_stats["attempted"] += 1
        heartbeat()
        set_step(f"Applying {apply_stats['attempted']}/{len(prepared)}: {job.title}")
        try:
            app = await asyncio.wait_for(
                execute_job_application(
                    db=db,
                    job_id=job.id,
                    resume_id=best_resume.id,
                    cover_letter=cover_letter,
                    method="auto",  # Smart routing decides email/portal/manual
                ),
                timeout=90,
            )
            if app is None:
                apply_stats["failed"] += 1
                log_event(f"{job.title}: no result (already applied or skipped)", "error")
            elif app.status == "applied":
                apply_stats["applied"] += 1
                log_event(f"Applied: {job.title} ({app.method})", "success")
            elif app.status == "needs_manual_action":
                apply_stats["needs_manual"] += 1
                log_event(f"{job.title}: needs manual action — {app.failure_reason or 'see screenshot'}", "warn")
            else:
                apply_stats["failed"] += 1
                log_event(f"{job.title}: unexpected status '{app.status}'", "error")
        except asyncio.TimeoutError:
            apply_stats["failed"] += 1
            log_event(f"{job.title}: timed out (90s)", "error")
            logger.warning(f"[Pipeline] Apply to '{job.title}' exceeded 90s — moved on to next job.")
        except Exception as e:
            apply_stats["failed"] += 1
            log_event(f"{job.title}: apply errored ({type(e).__name__})", "error")
            logger.error(f"[Pipeline] Apply to '{job.title}' errored (isolated): {e}")

    return apply_stats


async def generate_cover_letter_for_job(db: Session, job: Job, resume: Resume) -> str:
    company = db.query(Company).filter(Company.id == job.company_id).first()
    company_name = company.name if company else "Hiring Team"
    
    try:
        return await generate_tailored_cover_letter(
            job_title=job.title,
            company_name=company_name,
            job_description=job.description or job.title,
            resume_text=resume.parsed_text or ""
        )
    except Exception as e:
        logger.error(f"[Pipeline] LLM failed to generate cover letter: {e}")
        return "Please find attached my resume for your consideration."


async def run_daily_automation_pipeline(apply: bool | None = None, trigger: str = "manual"):
    """Runs one full cycle.

    Args:
        apply:
          - True  (manual trigger)  -> also SUBMITS applications (if apply_mode='real').
          - False (scheduled)       -> scrape + score + track only; never applies.
          - None  -> fall back to settings.auto_apply for the scheduled path.
        trigger: 'manual' (your button) or 'scheduled' (the 6-hourly engine).
                 Recorded on the durable run row (Run History page).

    This is the APPLY GATE: the risky submit step only ever runs when the caller
    explicitly requests it (i.e. your manual button click), never on a timer.

    DURABLE HISTORY (A3): every cycle opens a `pipeline_runs` row up front and
    finishes it on success/error, so the history survives restarts. A crash
    mid-run leaves it 'running' — the startup hook marks such rows
    'interrupted' (a fresh process can never have a live run).
    """
    if apply is None:
        apply = settings.auto_apply
    logger.info(f"[Pipeline] Starting job automation pipeline cycle (apply={'ON' if apply else 'OFF'}, trigger={trigger})...")
    # A4: unified live tracking for BOTH manual and scheduled runs (fresh event
    # feed, cleared stop request). The manual route's own reset_run is harmless.
    reset_run(start=True)
    db = SessionLocal()
    run = create_run(db, trigger)
    stats: dict = {}
    _last_step_commit = 0.0

    def _check_stopped() -> bool:
        """Called between phases. If the user hit Stop, close out the run row as
        'stopped' with the stats collected so far and end the cycle gracefully
        (the finally-block still closes the DB session)."""
        if not should_stop():
            return False
        stats["stopped"] = True
        log_event("Run stopped by user — finishing up.", "warn")
        touch_run_step(db, run, "Stopped by user.")
        finish_run_row(db, run, "stopped", stats)
        finish_run("stopped", "Stopped by user.")
        return True

    def _track_step(step: str) -> None:
        """Live step (in-memory) + durable (run row), persisted at most every
        10s so the per-keyword scrape updates don't commit on every card."""
        nonlocal _last_step_commit
        set_step(step)
        now = time.time()
        if now - _last_step_commit >= 10:
            touch_run_step(db, run, step)
            _last_step_commit = now

    try:
        # Parse SEARCH_KEYWORDS from Settings
        kw_list = [k.strip() for k in settings.search_keywords.split(",") if k.strip()]
        if not kw_list:
            kw_list = ["python developer"]

        # STEP 1: Scrape Jobs for all keywords
        _track_step(f"Scraping {len(kw_list)} keywords on Internshala + Naukri + Freshersworld…")
        logger.info(f"[Pipeline] Step 1/5: Running scrapers for keywords {kw_list} "
                    f"(location={settings.search_location}, max_per_portal={settings.max_per_portal})...")
        # Respect the jobs-only / internships-only choice (Scrape Types) + per-portal keywords.
        job_types = [t.strip() for t in settings.scrape_types.split(",") if t.strip()]
        naukri_kws = [k.strip() for k in settings.naukri_keywords.split(",") if k.strip()] or kw_list
        # Internshala + Freshersworld each run per-job_type × keyword; Naukri runs per
        # keyword but is skipped when internships-only.
        total_steps = (2 * max(1, len(job_types)) * len(kw_list)) + (0 if _is_internships_only(job_types) else len(naukri_kws))
        # Time-box the whole scrape so a single unresponsive portal page (bad cookie,
        # heavy JS) can never stall the pipeline indefinitely.
        try:
            scrape_stats = await asyncio.wait_for(
                run_all_scrapers(
                    db, keywords=kw_list, location=settings.search_location, max_per_portal=settings.max_per_portal,
                    on_progress=lambda i, k: _track_step(f"Scraping {i}/{total_steps}: {k}"),
                    job_types=job_types,
                    naukri_keywords=naukri_kws,
                    should_stop=should_stop,
                ),
                timeout=600,
            )
        except asyncio.TimeoutError:
            logger.warning("[Pipeline] Scrape step exceeded 10 min — proceeding with whatever was saved.")
            scrape_stats = {"saved": 0, "enriched": 0, "skipped": 0, "blacklisted": 0}
        stats["scraped_saved"] = scrape_stats.get("saved", 0)
        stats["scraped_enriched"] = scrape_stats.get("enriched", 0)
        log_event(f"Scrape done: +{scrape_stats.get('saved', 0)} new job(s).", "success")
        _track_step("Scraping done — saving jobs…")
        logger.info(f"[Pipeline] Scraped jobs statistics: {scrape_stats}")
        if _check_stopped():
            return

        # STEP 2: Semantic layer (embeddings + near-dup merge) then Score Jobs.
        # Runs here — AFTER the scrapers' browser is closed and BEFORE any LLM —
        # so the embedding model and the browser are never both in RAM at once.
        # prepare_semantic_layer NEVER raises: on any Ollama problem it just
        # returns zeros and scoring falls back to the pure-lexical path.
        _track_step("Embedding new jobs (semantic matching)…")
        embed_stats = await prepare_semantic_layer(db)
        stats["embedded_jobs"] = embed_stats["jobs"]
        stats["embedded_resumes"] = embed_stats["resumes"]
        stats["duplicates_merged"] = embed_stats["duplicates"]
        if embed_stats["jobs"] or embed_stats["resumes"]:
            logger.info(f"[Pipeline] Semantic layer: +{embed_stats['jobs']} job / +{embed_stats['resumes']} resume "
                        f"vector(s), {embed_stats['duplicates']} repost(s) merged.")
        # One-shot: previously-scored jobs just got their first vectors, so their
        # stored scores are on the old lexical scale. Rescore them onto the
        # hybrid scale so the whole board is comparable.
        if embed_stats["rescore_needed"]:
            _track_step("Rescoring existing jobs (semantic layer enabled)…")
            stats["rescored"] = rescore_scored_jobs(db)
            logger.info(f"[Pipeline] Rescored {stats['rescored']} existing jobs onto the hybrid scale.")

        _track_step("Scoring jobs against your resumes…")
        logger.info("[Pipeline] Step 2/5: Scoring new listings...")
        scored_count = score_unmatched_jobs(db)
        stats["scored"] = scored_count
        _track_step(f"Scored {scored_count} jobs.")
        logger.info(f"[Pipeline] Scored {scored_count} new listings.")
        if _check_stopped():
            return

        # STEP 3: Auto-Apply Engine (with Smart Routing + Rate Limiting)
        # APPLY GATE: skipped entirely on scheduled runs unless the user enabled AUTO_APPLY.
        if not apply:
            stats["apply_skipped"] = True
            logger.info("[Pipeline] Step 3/5: APPLY GATE — automatic run does not apply. Skipping apply step.")
        else:
            _track_step("Applying to matched jobs…")
            stats.update(await _run_apply_step(db))
            _ap = stats.get("applied", 0)
            _nm = stats.get("needs_manual", 0)
            _fl = stats.get("failed", 0)
            log_event(f"Apply pass done: {_ap} applied, {_nm} need action, {_fl} failed.",
                      "success" if _fl == 0 else "warn")
        if _check_stopped():
            return

        # STEP 4: Scan Recruiter Response Emails
        _track_step("Syncing recruiter email responses…")
        logger.info("[Pipeline] Step 4/5: Scanning recruiter response emails via IMAP...")
        email_count = scan_inbox(db, max_emails=10)
        stats["emails"] = email_count
        _track_step(f"Scanned {email_count} emails.")
        logger.info(f"[Pipeline] Scanned {email_count} emails.")
        if _check_stopped():
            return

        # STEP 5: Record Daily Snapshot
        _track_step("Saving daily analytics snapshot…")
        logger.info("[Pipeline] Step 5/5: Generating daily progress analytics snapshot...")
        today = date.today()
        from models.application import Application
        total_applied = db.query(Application).count()
        total_interviews = db.query(Application).filter(Application.status == "interview").count()
        total_rejected = db.query(Application).filter(Application.status == "rejected").count()

        snapshot = db.query(AnalyticsSnapshot).filter(AnalyticsSnapshot.date == today).first()
        if not snapshot:
            snapshot = AnalyticsSnapshot(date=today)
            db.add(snapshot)

        snapshot.total_applied = total_applied
        snapshot.total_responses = total_interviews + total_rejected
        snapshot.total_interviews = total_interviews
        db.commit()
        logger.info("[Pipeline] Snapshot successfully updated.")
        heartbeat()

        # Finish the durable run row (success) — then the in-memory state.
        touch_run_step(db, run, "Done.")
        finish_run_row(db, run, "success", stats)

    except Exception as e:
        logger.exception(f"[Pipeline] Fatal error during automation cycle: {e}")
        db.rollback()
        finish_run("error", f"Pipeline failed: {type(e).__name__}: {e}")
        finish_run_row(db, run, "error", stats, error=f"{type(e).__name__}: {e}")
    finally:
        db.close()
        logger.info("[Pipeline] Pipeline cycle completed.")
