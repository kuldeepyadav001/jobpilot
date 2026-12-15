"""Safe browser-action helpers for the apply engine.

This is the reliability layer that replaces the old pattern of blind
``page.wait_for_timeout(...)`` sleeps + ad-hoc ``try/except`` clicks. It gives us:

  * condition-based waiting — proceed as soon as the page is *actually* ready, and
    wait as long as it needs instead of a fixed sleep (faster AND more reliable);
  * a **screenshot** + a **structured reason code** whenever an apply is not a
    clean "applied", so we can finally see *why* a job was routed to "needs action".

No new dependency — pure Playwright + the standard library.
"""
import asyncio
import random
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional

from loguru import logger
from playwright.async_api import Page


# --- Structured reason codes (what the UI + logs show when an apply != "applied") ---
REASON_OK = "ok"
REASON_NOT_LOGGED_IN = "not_logged_in"
REASON_NO_APPLY_BUTTON = "no_apply_button"
REASON_EXTERNAL_REDIRECT = "external_redirect"
REASON_NO_SUBMIT = "no_submit"
REASON_NOT_CONFIRMED = "not_confirmed"
REASON_UNSUPPORTED_PORTAL = "unsupported_portal"
REASON_RECAPTCHA = "recaptcha"
REASON_NO_RECIPIENT = "no_recipient_email"
REASON_EMAIL_FAILED = "email_send_failed"
REASON_ERROR = "error"

# Human-readable labels for the UI.
REASON_LABELS = {
    REASON_OK: "No problem",
    REASON_NOT_LOGGED_IN: "Not logged in — refresh the cookie",
    REASON_NO_APPLY_BUTTON: "No apply button found on the page",
    REASON_EXTERNAL_REDIRECT: "Applies on an external site (company / LinkedIn)",
    REASON_NO_SUBMIT: "No final submit button found",
    REASON_NOT_CONFIRMED: "Submitted but could not confirm success",
    REASON_UNSUPPORTED_PORTAL: "This portal has no supported auto-apply",
    REASON_RECAPTCHA: "A reCAPTCHA challenge blocked it",
    REASON_NO_RECIPIENT: "No recruiter email found",
    REASON_EMAIL_FAILED: "Failed to send the email",
    REASON_ERROR: "An error occurred",
}


@dataclass
class ApplyResult:
    """Structured outcome of one apply attempt."""
    status: str                       # "applied" | "needs_manual_action" | "email"
    method: Optional[str] = None      # "email" | "portal" | "manual"
    email: Optional[str] = None       # recruiter email (email route)
    reason: str = REASON_OK
    detail: str = ""
    screenshot_path: Optional[str] = None


async def jitter(a: float = 0.3, b: float = 0.8) -> None:
    """Sleep a random delay — makes actions look less robotic and de-couples retries."""
    await asyncio.sleep(random.uniform(a, b))


async def settle(page: Page, idle_timeout: int = 6000) -> None:
    """Wait until the page is quiet (finished loading) instead of a fixed sleep.

    Best-effort: proceeds even if the network never fully idles (some portals hold
    a websocket open) — a short jitter rather than hanging until the timeout.
    """
    try:
        await page.wait_for_load_state("networkidle", timeout=idle_timeout)
    except Exception:
        await jitter(0.3, 0.7)


async def safe_goto(page: Page, url: str, timeout: int = 45000) -> None:
    """Navigate, then settle until the page is quiet (replaces goto + fixed sleep)."""
    await page.goto(url, wait_until="domcontentloaded", timeout=timeout)
    await settle(page, idle_timeout=8000)


async def wait_visible(page: Page, selector: str, timeout: int = 8000) -> bool:
    """True if `selector` becomes visible within `timeout`."""
    try:
        await page.wait_for_selector(selector, state="visible", timeout=timeout)
        return True
    except Exception:
        return False


def looks_like_recaptcha(page: Page) -> bool:
    """Cheap reCAPTCHA signal (URL) — we do not solve challenges, we flag them."""
    url = (page.url or "").lower()
    return "recaptcha" in url or "g-recaptcha" in url


async def capture_failure(page: Page, reason: str, base_dir) -> Optional[str]:
    """Save a screenshot of the current page; return its path (or None).

    This is what finally lets us debug *why* an apply failed — the old code gave
    only a log line and no image.
    """
    try:
        d = Path(str(base_dir))
        d.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_reason = "".join(c if c.isalnum() else "_" for c in reason)[:40]
        path = d / f"{ts}_{safe_reason}.png"
        await page.screenshot(path=str(path), full_page=False)
        if path.exists():
            logger.info(f"[Apply] Failure screenshot saved: {path}")
            return str(path)
    except Exception as e:
        logger.debug(f"[Apply] Could not capture screenshot: {e}")
    return None
