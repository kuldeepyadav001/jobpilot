"""B1 — Auto Status Scanner: the "what happened after I applied?" loop.

Every run:
  1. Loads every ACTIVE application (applied / viewed / responded / interview /
     pending / needs_manual_action / failed — terminal offer+rejected are done).
  2. Per portal with a session cookie: opens the portal's My-Applications page
     in one headless Chromium (same cookie-injection mechanism as the apply
     engine), parses the listed applications, and reconciles each row against
     our Job/Application rows.
  3. A portal reading moves the Kanban card only when `should_update` says so
     (forward moves; manual states protected; portal 'rejected' is trusted).
     Every change -> status_history audit row + an Alert (the UI's Alerts
     page) + a live-feed line.

The browser parsing is deliberately tolerant (anchor hrefs that look like job
links + known status phrases in the row text) because we cannot verify the
portals' DOM from here. When a page yields ZERO rows we save a debug
screenshot (data/status_scan_debug_<portal>.png) so the first live run can be
tuned in minutes. The scan is READ-ONLY: it never clicks apply/submit.
"""
import os
from typing import Dict, List, Tuple

from loguru import logger
from sqlalchemy.orm import Session

from core.database import SessionLocal
from models.alert import Alert
from models.application import Application
from models.company import Company
from models.job import Job
from models.status_history import StatusHistory
from engine.status_mapping import (
    PORTAL_STATUS_MAP, extract_job_token, map_portal_status, normalize_title,
    should_update,
)
from scrapers.base import BaseBrowser
from scheduler.run_state import (
    create_run, finish_run, finish_run_row, log_event, reset_run,
    set_step, should_stop, touch_run_step,
)

# Where each portal lists the user's applications (candidate URLs — we try
# them in order until one yields rows; Naukri's path has moved around).
PORTAL_SCAN_URLS: Dict[str, List[str]] = {
    "internshala": ["https://internshala.com/account/my_applications/"],
    "naukri": [
        "https://www.naukri.com/mypage/appliedjobs",
        "https://www.naukri.com/mypage/appliedjobslist",
    ],
}
PORTAL_DOMAIN = {"internshala": ".internshala.com", "naukri": ".naukri.com"}
PORTAL_COOKIE_ENV = {"internshala": "INTERNSHALA_COOKIE", "naukri": "NAUKRI_COOKIE"}
PORTAL_LABEL = {"internshala": "Internshala", "naukri": "Naukri"}

# Application states the scanner still tracks. 'offer' and 'rejected' are
# terminal here (a portal can still override with 'rejected' — the only
# backward move allowed by should_update).
ACTIVE_STATUSES = ("applied", "viewed", "responded", "interview",
                   "pending", "needs_manual_action", "failed")

_FEED_KIND = {
    "offer": "success",
    "interview": "success",
    "responded": "success",
    "viewed": "info",
    "applied": "info",
    "rejected": "warn",
}


def _is_login_page(url: str) -> bool:
    u = (url or "").lower()
    return "login" in u or "signin" in u or "sign-in" in u or "auth" in u


async def _parse_application_rows(page, portal: str) -> List[dict]:
    """Extracts candidate application rows from the portal's My-Applications
    page. Returns [{title, href, text}] — `text` is the row's visible text
    (the status phrase is matched against it in Python, below).

    Tolerant on purpose: we look for anchors whose href points at a job page
    (Internshala: /internships|jobs/<slug>.html; Naukri: ?nid= or /jobdetails/)
    and take the nearest block-level container's text as the row.
    """
    try:
        return await page.evaluate(
            """(portal) => {
                const out = [];
                const seen = new Set();
                const anchors = Array.from(document.querySelectorAll('a[href]'));
                for (const a of anchors) {
                    const href = a.href || '';
                    const isJob = portal === 'naukri'
                        ? (href.includes('nid=') || href.includes('/jobdetails/'))
                        : (/(internships|jobs)\\/[^\\/]+\\.html/.test(href));
                    if (!isJob) continue;
                    // Walk up to a reasonable row container (max 5 levels).
                    let el = a;
                    for (let i = 0; i < 5 && el.parentElement; i++) {
                        const p = el.parentElement;
                        const tag = p.tagName.toLowerCase();
                        if (tag === 'li' || tag === 'article' || tag === 'tr') { el = p; break; }
                        if (tag === 'div' && p.innerText && p.innerText.length > 60) { el = p; break; }
                        el = p;
                    }
                    const nid = (href.match(/[?&]nid=(\\d+)/) || [''])[1];
                    const key = (portal === 'naukri' && nid) ? ('nid:' + nid) : href.split('?')[0];
                    if (seen.has(key)) continue;
                    seen.add(key);
                    out.push({
                        title: (a.innerText || a.textContent || '').trim().slice(0, 300),
                        href: href,
                        text: (el.innerText || '').trim().slice(0, 1200),
                    });
                }
                return out;
            }""",
            portal,
        ) or []
    except Exception as e:
        logger.warning(f"[StatusScan] Row parse failed on {portal}: {e}")
        return []


def reconcile(db: Session, portal: str, rows: List[dict],
              apps: List[Application], job_map: Dict[int, Job]) -> Tuple[int, int, int]:
    """Matches parsed portal rows to our applications and applies allowed
    status moves. PURE DB logic — fully unit-testable without a browser.

    Returns (updated, alerts_created, unmatched_rows).
    """
    # Index our apps for matching: by portal job token and by normalized title.
    by_token: Dict[str, Tuple[Application, Job]] = {}
    by_title: Dict[str, Tuple[Application, Job]] = {}
    for app in apps:
        job = job_map.get(app.job_id)
        if not job:
            continue
        tok = extract_job_token(portal, job.url)
        if tok:
            by_token.setdefault(tok, (app, job))
        nt = normalize_title(job.title)
        if nt:
            by_title.setdefault(nt, (app, job))

    updated = 0
    alerts_created = 0
    unmatched = 0

    for row in rows:
        href = row.get("href", "")
        tok = extract_job_token(portal, href)
        hit = by_token.get(tok)
        if not hit:
            # Fallback: normalized title equality.
            hit = by_title.get(normalize_title(row.get("title", "")))
        if not hit:
            unmatched += 1
            continue

        app, job = hit
        mapped, phrase = map_portal_status(portal, row.get("text") or row.get("title", ""))
        if not mapped or mapped == app.status or not should_update(app.status, mapped):
            continue

        old = app.status
        app.status = mapped
        db.add(StatusHistory(application_id=app.id, old_status=old,
                             new_status=mapped, trigger="auto"))
        company = db.get(Company, job.company_id)
        db.add(Alert(
            application_id=app.id,
            portal=portal,
            job_title=job.title[:500],
            company=(company.name if company else None),
            old_status=old,
            new_status=mapped,
            portal_note=phrase or None,
        ))
        updated += 1
        alerts_created += 1
        log_event(
            f"{PORTAL_LABEL.get(portal, portal)}: {job.title} — {old} → {mapped}"
            + (f" (portal: {phrase})" if phrase else ""),
            _FEED_KIND.get(mapped, "info"),
        )

    db.commit()
    return updated, alerts_created, unmatched


async def _scan_portal(db: Session, run, portal: str,
                       portal_apps: List[Application],
                       job_map: Dict[int, Job]) -> Dict:
    """One portal: open the applications page, parse rows, reconcile.
    Returns per-portal stats. Never raises (browser problems degrade to
    skipped + a feed warning)."""
    pstats: Dict = {"checked": len(portal_apps), "rows": 0}
    cookie = os.getenv(PORTAL_COOKIE_ENV[portal], "")
    if not cookie:
        log_event(f"{PORTAL_LABEL.get(portal, portal)}: no session cookie set — skipped.", "warn")
        pstats["skipped"] = "no_cookie"
        return pstats

    rows: List[dict] = []
    stale_session = False
    screenshot_saved = None
    browser = BaseBrowser(headless=True)
    try:
        page = await browser.init_browser(cookie_string=cookie,
                                          domain=PORTAL_DOMAIN[portal])
        for url in PORTAL_SCAN_URLS[portal]:
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=45000)
            except Exception as e:
                logger.warning(f"[StatusScan] {portal} goto failed ({url}): {e}")
                continue
            if _is_login_page(page.url):
                stale_session = True
                break
            await page.wait_for_timeout(2500)  # let the SPA render
            rows = await _parse_application_rows(page, portal)
            if rows:
                break
        # Zero rows: the page moved or the login check missed. Keep a debug
        # screenshot so the first live run can be tuned in minutes.
        if not rows and not stale_session:
            try:
                shot = os.path.join(os.getcwd(), "data",
                                    f"status_scan_debug_{portal}.png")
                os.makedirs(os.path.dirname(shot), exist_ok=True)
                await page.screenshot(path=shot, full_page=True)
                screenshot_saved = shot
            except Exception as e:
                logger.warning(f"[StatusScan] debug screenshot failed ({portal}): {e}")
    except Exception as e:
        logger.warning(f"[StatusScan] {portal} browser error: {e}")
        log_event(f"{PORTAL_LABEL.get(portal, portal)}: browser error — skipped ({e}).", "warn")
        pstats["skipped"] = "browser_error"
    finally:
        await browser.close()

    pstats["rows"] = len(rows)
    if stale_session:
        log_event(f"{PORTAL_LABEL.get(portal, portal)}: session looks stale (redirected to login). "
                  "Re-capture the cookie in Settings.", "warn")
        pstats["skipped"] = "stale_session"
    elif not rows:
        where = f" (screenshot: {screenshot_saved})" if screenshot_saved else ""
        log_event(f"{PORTAL_LABEL.get(portal, portal)}: parsed 0 rows — the page layout may "
                  f"have changed. Check the Settings session, then tune the scanner{where}.", "warn")
        pstats["skipped"] = "no_rows_parsed"
    else:
        updated, alerts_created, unmatched = reconcile(
            db, portal, rows, portal_apps, job_map)
        pstats.update({"updated": updated, "alerts": alerts_created,
                       "unmatched": unmatched})
        if updated:
            log_event(f"{PORTAL_LABEL.get(portal, portal)}: {updated} application(s) updated.", "success")
        else:
            log_event(f"{PORTAL_LABEL.get(portal, portal)}: no status changes "
                      f"({len(rows)} rows checked).", "info")
    return pstats


async def run_status_scan(trigger: str = "manual") -> dict:
    """One full scan across all portals with an active session.

    Participates in the shared run-state (A4): the LiveRunPanel shows the scan
    live (kind='status_scan'), Stop works, and the run is persisted in
    pipeline_runs (trigger='manual'|'scheduled').
    """
    reset_run(start=True, kind="status_scan")
    db = SessionLocal()
    run = create_run(db, trigger=trigger)
    stats: Dict = {"portals_scanned": 0, "checked": 0, "rows_found": 0,
                   "updated": 0, "alerts": 0, "unmatched": 0, "by_portal": {}}
    try:
        apps = (
            db.query(Application)
            .join(Job, Application.job_id == Job.id)
            .filter(Job.portal.in_(list(PORTAL_SCAN_URLS)),
                    Application.status.in_(list(ACTIVE_STATUSES)))
            .all()
        )
        stats["checked"] = len(apps)
        log_event(f"Scanning {len(apps)} active application(s) on the portals…", "info")
        if not apps:
            log_event("No active applications to scan.", "info")

        job_map = {j.id: j for j in
                   db.query(Job).filter(Job.id.in_([a.job_id for a in apps])).all()} \
            if apps else {}

        for portal in PORTAL_SCAN_URLS:
            if should_stop():
                break
            portal_apps = [a for a in apps if a.job_id in job_map
                           and job_map[a.job_id].portal == portal]
            if not portal_apps:
                continue
            set_step(f"Scanning {PORTAL_LABEL.get(portal, portal)}…")
            touch_run_step(db, run, f"Scanning {portal}…")
            pstats = await _scan_portal(db, run, portal, portal_apps, job_map)
            stats["portals_scanned"] += 1
            stats["rows_found"] += pstats.get("rows", 0)
            stats["updated"] += pstats.get("updated", 0)
            stats["alerts"] += pstats.get("alerts", 0)
            stats["unmatched"] += pstats.get("unmatched", 0)
            stats["by_portal"][portal] = pstats

        if should_stop():
            finish_run_row(db, run, "stopped", stats)
            finish_run("stopped", "Status scan stopped by user.")
            return stats

        finish_run_row(db, run, "success", stats)
        finish_run("success", f"Status scan done — {stats['updated']} update(s), "
                              f"{stats['alerts']} alert(s).")
        return stats
    except Exception as e:
        logger.exception("[StatusScan] Scan failed")
        try:
            finish_run_row(db, run, "error", stats, str(e))
        finally:
            finish_run("error", f"Status scan failed: {e}")
        raise
    finally:
        db.close()
