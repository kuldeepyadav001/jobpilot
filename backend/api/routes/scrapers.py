"""Scraper diagnostic + control endpoints (single-user local tool).

DRY-RUN: scrapes the live portals but saves nothing, so you can validate the
scrapers before trusting the pipeline. Because scraping opens a headless browser
and can take minutes, it runs in the BACKGROUND (mirroring the pipeline trigger)
so the HTTP request never times out — polls GET /status for progress.
"""
import asyncio
import threading
import time

from fastapi import APIRouter, Query, HTTPException
from pydantic import BaseModel
from typing import List, Optional

from core.config import settings
from scrapers.service import scrape_diagnostics

router = APIRouter(prefix="/scrapers", tags=["Scrapers"])

# In-memory, single-run tracker (single-user local tool; matches pipeline trigger).
_run_lock = threading.Lock()
_state = {
    "running": False,
    "status": "idle",           # idle | running | success | error
    "message": "No run yet.",
    "keywords": [],
    "location": None,
    "max_per_portal": None,
    "results": [],
    "started_at": None,
    "completed_at": None,
}


class DiagStart(BaseModel):
    started: bool
    message: str


class DiagStatus(BaseModel):
    running: bool
    status: str
    message: str
    keywords: List[str]
    location: Optional[str]
    max_per_portal: Optional[int]
    results: List[dict]


async def _background_diag(keywords: List[str], location: str, max_per_portal: int):
    global _state
    try:
        report = await scrape_diagnostics(keywords, location, max_per_portal)
        _state["results"] = report["results"]
        _state["status"] = "success"
        _state["message"] = "Dry-run scrape complete."
    except Exception as e:  # noqa: BLE001
        _state["status"] = "error"
        _state["message"] = f"{type(e).__name__}: {e}"
    finally:
        _state["running"] = False
        _state["completed_at"] = time.time()


@router.post("/diagnostics", response_model=DiagStart)
async def start_diagnostics(
    keywords: str = Query(None, description="Comma-separated keywords. Defaults to SEARCH_KEYWORDS."),
    location: str = Query(None),
    max_per_portal: int = Query(None, ge=1, le=30),
):
    """Starts a background dry-run scrape (saves nothing) and returns immediately."""
    with _run_lock:
        if _state["running"]:
            raise HTTPException(409, "A diagnostic scrape is already in progress.")

        kw_list = _resolve_keywords(keywords)
        env_location = location or settings.search_location
        mpp = max_per_portal or settings.max_per_portal

        _state.update({
            "running": True,
            "status": "running",
            "message": "Dry-run scrape started.",
            "keywords": kw_list,
            "location": env_location,
            "max_per_portal": mpp,
            "results": [],
            "started_at": time.time(),
            "completed_at": None,
        })
        asyncio.create_task(_background_diag(kw_list, env_location, mpp))

    return DiagStart(started=True, message="Dry-run scrape started in background.")


@router.get("/diagnostics/status", response_model=DiagStatus)
def diagnostics_status():
    return DiagStatus(
        running=_state["running"],
        status=_state["status"],
        message=_state["message"],
        keywords=_state["keywords"],
        location=_state["location"],
        max_per_portal=_state["max_per_portal"],
        results=_state["results"],
    )


class SessionCheck(BaseModel):
    portal: str
    ok: bool
    logged_in: bool
    message: str
    cookies_injected: int
    final_url: str = ""


async def _check_session(portal: str) -> SessionCheck:
    """Deterministically verifies the configured cookie by navigating to an
    AUTH-REQUIRED page and checking for a login redirect.

    The old check inspected the portal homepage for a profile element, which Naukri
    renders unreliably -> frequent FALSE "not logged in" even with a valid cookie.
    Instead we navigate to a route that only loads when you are signed in, and
    treat a redirect-to-login (or 'Login' page) as the definitive "not logged in"
    signal. We also report how many cookies were actually injected."""
    import os
    from scrapers.base import BaseBrowser

    if portal == "naukri":
        start_url = "https://www.naukri.com/mnjuser/homepage"  # logged-in dashboard
        cookie_env = os.getenv("NAUKRI_COOKIE", "")
        domain = ".naukri.com"
    elif portal == "cutshort":
        start_url = "https://cutshort.io/profile"  # logged-in profile
        cookie_env = os.getenv("CUTSHORT_COOKIE", "")
        domain = ".cutshort.io"
    else:
        start_url = "https://internshala.com/student/dashboard"  # logged-in dashboard
        cookie_env = os.getenv("INTERNSHALA_COOKIE", "")
        domain = ".internshala.com"

    if not cookie_env:
        return SessionCheck(portal=portal, ok=False, logged_in=False,
                            message=f"No {portal.upper()}_COOKIE set in .env.", cookies_injected=0)

    browser = BaseBrowser(headless=True)
    try:
        page = await browser.init_browser(cookie_string=cookie_env, domain=domain)
        # Confirm how many cookies were actually injected into the context.
        try:
            ctx_cookies = await browser.context.cookies()
            injected = len(ctx_cookies)
        except Exception:
            injected = 0

        await page.goto(start_url, wait_until="domcontentloaded", timeout=45000)
        await page.wait_for_timeout(3000)
        final_url = page.url

        # DEFINITIVE check: did we get redirected to a login / register / error page?
        login_markers = ["/login", "signin", "sign-in", "register", "login.php", "auth", "guest"]
        redirected = any(m in final_url.lower() for m in login_markers)
        # A logged-in dashboard won't match those markers.
        logged_in = not redirected and injected > 0

        if logged_in:
            msg = f"Logged in (cookie valid). {injected} cookies injected."
        elif injected == 0:
            msg = "NO cookies were injected (got string but none parsed). Check NAUKRI_COOKIE format in .env."
        else:
            msg = ("Got to a login page — the session cookies did NOT authenticate "
                   "(expired, or copied from a page that wasn't the logged-in session). "
                   f"Injected {injected} cookies; landed on {final_url}")
        return SessionCheck(portal=portal, ok=logged_in, logged_in=logged_in,
                            message=msg, cookies_injected=injected, final_url=final_url)
    except Exception as e:
        return SessionCheck(portal=portal, ok=False, logged_in=False,
                            message=f"Session check error: {type(e).__name__}: {e}", cookies_injected=0)
    finally:
        await browser.close()


@router.get("/session-check", response_model=List[SessionCheck])
async def session_check(portal: str = Query("internshala")):
    """Verifies the configured cookie actually logs into the portal (real test)."""
    return [await _check_session(portal)]


def _resolve_keywords(keywords: Optional[str]) -> List[str]:
    if keywords and keywords.strip():
        return [k.strip() for k in keywords.split(",") if k.strip()]
    kv = [k.strip() for k in settings.search_keywords.split(",") if k.strip()]
    return kv or ["python developer"]
