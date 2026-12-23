import os
from contextlib import suppress
from typing import Optional, Tuple
from loguru import logger
from scrapers.base import BaseBrowser
from core.config import settings
from engine.browser_actions import (
    ApplyResult, safe_goto, settle, wait_visible, looks_like_recaptcha, capture_failure,
    REASON_OK, REASON_NOT_LOGGED_IN, REASON_NO_APPLY_BUTTON,
    REASON_EXTERNAL_REDIRECT, REASON_NO_SUBMIT, REASON_NOT_CONFIRMED,
    REASON_UNSUPPORTED_PORTAL, REASON_RECAPTCHA, REASON_ERROR,
)


class PlaywrightApplyEngine(BaseBrowser):
    """
    Automates interactions on job portals using pre-established session cookies.
    Includes smart apply method detection.

    Reliability layer (Batch 1):
      * ONE browser per apply — detect + apply happen on the SAME page (no more
        double launch / re-navigation).
      * condition-based waits (``settle``/``safe_goto``) instead of fixed sleeps.
      * every non-"applied" outcome carries a structured ``reason`` + a screenshot,
        so the UI can show *why* a job needs action.
    """

    def __init__(self, headless: bool = True):
        super().__init__(headless=headless)

    # ------------------------------------------------------------------ helpers
    async def _fail(self, page, reason: str, detail: str = "") -> ApplyResult:
        """Build a needs_manual_action result, capturing a failure screenshot."""
        shot = await capture_failure(page, reason, settings.screenshot_dir)
        return ApplyResult(status="needs_manual_action", reason=reason, detail=detail, screenshot_path=shot)

    # ------------------------------------------------- single-session entry point
    async def run_apply(self, job_url: str, portal: str, cover_letter: str,
                        method: str = "auto", resume_file: Optional[str] = None) -> ApplyResult:
        """Detect the apply method and apply, all in ONE browser session.

        Returns an ApplyResult:
          * status="email" + email        -> recruiter mail found (send it externally)
          * status="applied"              -> portal submit confirmed
          * status="needs_manual_action"  -> ``reason`` + ``screenshot_path`` explain why
        """
        if method == "manual":
            return ApplyResult(status="needs_manual_action", method="manual",
                               reason=REASON_OK, detail="manual apply requested")

        cookie_string = os.getenv(f"{portal.upper()}_COOKIE", "")
        # Most portals are .<name>.com — Cutshort's jobseeker board lives on
        # cutshort.io (cutshort.ai is the employer product).
        domain = {"cutshort": ".cutshort.io"}.get(portal, f".{portal}.com")
        page = await self.init_browser(cookie_string=cookie_string, domain=domain)
        try:
            await safe_goto(page, job_url)

            if method == "auto":
                detected, email, reason = await self._detect_on_page(page, portal)
                if detected == "email":
                    return ApplyResult(status="email", method="email", email=email, reason=REASON_OK)
                if detected == "manual":
                    return ApplyResult(status="needs_manual_action", method="manual", reason=reason)
                method = "portal"

            if portal == "internshala":
                return await self._apply_internshala_on_page(page, cover_letter)
            if portal == "naukri":
                return await self._apply_naukri_on_page(page, cover_letter)
            if portal == "cutshort":
                if not cookie_string:
                    return ApplyResult(
                        status="needs_manual_action", method="portal",
                        reason=REASON_NOT_LOGGED_IN,
                        detail="CUTSHORT_COOKIE is not set in .env — add it (see Settings) to auto-apply on Cutshort.",
                    )
                return await self._apply_cutshort_on_page(page, cover_letter, resume_file)

            logger.info(f"[Apply] Portal '{portal}' has no supported auto-submit -> manual.")
            return ApplyResult(status="needs_manual_action", method="manual",
                               reason=REASON_UNSUPPORTED_PORTAL)
        except Exception as e:
            logger.error(f"[Apply] Error: {e}")
            return await self._fail(page, REASON_ERROR, str(e))
        finally:
            await self.close()

    # ---------------------------------------------------------- detection (page)
    async def _detect_on_page(self, page, portal: str) -> Tuple[str, Optional[str], str]:
        """Scan the (already open) job page. Returns (method, email, reason)."""
        wait_visible(page, "body", timeout=5000)

        # Check 1: mailto links (email apply)
        BLOCKED_DOMAINS = ["internshala.com", "naukri.com", "support", "complaints", "noreply", "no-reply"]
        mailto_links = await page.query_selector_all("a[href^='mailto:']")
        for link in mailto_links:
            href = await link.get_attribute("href")
            if not href:
                continue
            email = href.replace("mailto:", "").split("?")[0].strip().lower()
            if not email or "@" not in email:
                continue
            if any(blocked in email for blocked in BLOCKED_DOMAINS):
                continue
            logger.info(f"[Smart Route] Detected recruiter email: {email}")
            return "email", email, REASON_OK

        # Check 2: on-page Easy Apply triggers
        apply_selectors = [
            "button#easy_apply_button", ".apply_now_button", "button[class*='apply']",
            "a[class*='apply']", ".btn-apply", "#apply-button",
            "button:has-text('Apply')", "button:has-text('Easy Apply')",
            "a:has-text('Apply now')", "a:has-text('Apply Now')",
            "a[href*='interstitial/application']",
        ]
        for selector in apply_selectors:
            try:
                btn = await page.query_selector(selector)
                if btn and await btn.is_visible():
                    logger.info(f"[Smart Route] Detected portal apply button: {selector}")
                    return "portal", None, REASON_OK
            except Exception:
                continue

        # Check 3: external redirect links
        external_selectors = [
            "a[href*='linkedin.com/jobs']", "a[href*='careers.']", "a[href*='jobs.']",
            "a:has-text('Apply on company website')", "a:has-text('Apply on LinkedIn')",
        ]
        for selector in external_selectors:
            try:
                if await page.query_selector(selector):
                    logger.info(f"[Smart Route] Detected external redirect: {selector}")
                    return "manual", None, REASON_EXTERNAL_REDIRECT
            except Exception:
                continue

        logger.warning("[Smart Route] No apply method detected.")
        return "manual", None, REASON_NO_APPLY_BUTTON

    # Keep the old public signature (back-compat / tests).
    async def detect_apply_method(self, job_url: str, portal: str) -> Tuple[str, Optional[str]]:
        cookie_string = os.getenv(f"{portal.upper()}_COOKIE", "")
        domain = {"cutshort": ".cutshort.io"}.get(portal, f".{portal}.com")
        page = await self.init_browser(cookie_string=cookie_string, domain=domain)
        try:
            await safe_goto(page, job_url)
            method, email, _ = await self._detect_on_page(page, portal)
            return method, email
        except Exception as e:
            logger.error(f"[Smart Route] Detection failed: {e}")
            return "manual", None
        finally:
            await self.close()

    # ------------------------------------------------- unchanged verification bits
    async def _is_logged_in(self, page) -> bool:
        """Checks the page for evidence we're NOT signed in (so we can fail fast)."""
        login_redirect = await page.query_selector("a[href*='/login/'], #sign_up, .login_btn, button:has-text('Login')")
        if login_redirect:
            return False
        return True

    async def _confirmed_applied_page_probe(self, page) -> bool:
        """Testable probe: returns True if the page matches any post-submit success signal."""
        success_selectors = [
            "text=Application submitted", "text=You've applied", "text=You have applied",
            "text=Successfully applied", "text=Already applied", "text=Applied",
        ]
        for sel in success_selectors:
            try:
                found = await page.query_selector(sel)
                if found:
                    return True
            except Exception:
                continue
        return False

    async def _confirmed_applied(self, page) -> bool:
        """True only if the apply actually went through — checks for a success signal."""
        success_selectors = [
            "text=Application submitted", "text=You've applied", "text=You have applied",
            "text=Successfully applied", "text=Already applied", ".already_applied", "text=Applied",
        ]
        for sel in success_selectors:
            try:
                if await page.query_selector(sel):
                    return True
            except Exception:
                continue
        try:
            btn = await page.query_selector("button#easy_apply_button, .apply_now_button")
            if btn:
                disabled = await btn.get_attribute("disabled")
                cls = (await btn.get_attribute("class")) or ""
                if disabled is not None or "applied" in cls.lower():
                    return True
        except Exception:
            pass
        return False

    # ----------------------------------------------------- Internshala (on page)
    async def _apply_internshala_on_page(self, page, cover_letter: str) -> ApplyResult:
        try:
            already_applied = (await page.query_selector("text=Already applied")
                               or await page.query_selector(".already_applied"))
            if already_applied:
                return ApplyResult(status="applied", reason=REASON_OK, detail="already applied")

            if not await self._is_logged_in(page):
                return await self._fail(page, REASON_NOT_LOGGED_IN, "cookie may be stale")

            apply_btn = (
                await page.query_selector("button#easy_apply_button, .apply_now_button")
                or await page.query_selector("a:has-text('Apply now')")
                or await page.query_selector("a:has-text('Apply Now')")
                or await page.query_selector("a[href*='interstitial/application']")
            )
            if not apply_btn:
                return await self._fail(page, REASON_NO_APPLY_BUTTON, "no apply link/button found")

            if looks_like_recaptcha(page):
                return await self._fail(page, REASON_RECAPTCHA, "reCAPTCHA challenge present")

            await apply_btn.click()
            await settle(page)
            logger.info(f"[Portal Apply] After clicking apply, now at: {page.url}")

            # The interstitial form can be one page or a continue->confirm->submit
            # sequence. Loop until a real submit is confirmed or the page stops moving.
            for _step in range(4):
                # Fill the cover-letter 'why should you be hired' box.
                textareas = await page.query_selector_all("textarea")
                for area in textareas:
                    placeholder = (await area.get_attribute("placeholder")) or ""
                    label = (await area.inner_text()) or ""
                    if "why should you be hired" in label.lower() or "cover letter" in placeholder.lower() or len(textareas) == 1:
                        try:
                            await area.fill(cover_letter)
                        except Exception:
                            pass
                        break

                # Tick any required 'I accept / I agree' checkboxes so submit is allowed.
                checks = await page.query_selector_all(
                    "input[type='checkbox']:not(:checked), input[type='radio']"
                )
                with suppress(Exception):
                    for c in checks[:12]:
                        try:
                            await c.check(timeout=1500)
                        except Exception:
                            pass

                # APPLY GATE: in dry-run, reach the confirmation form but do NOT submit.
                if settings.apply_mode != "real":
                    logger.info("[Portal Apply] DRY_RUN: stopped before final submit.")
                    shot = await capture_failure(page, "dry_run_stop", settings.screenshot_dir)
                    return ApplyResult(status="needs_manual_action", reason=REASON_OK,
                                       detail="DRY_RUN: stopped before submit", screenshot_path=shot)

                submit_btn = await page.query_selector(
                    "input[type='submit'], button[type='submit'], #submit, "
                    "button:has-text('Submit Application'), button:has-text('Submit'), "
                    "button:has-text('Apply'), a:has-text('Continue'), "
                    "button:has-text('Continue'), button:has-text('Confirm')"
                )
                if not submit_btn:
                    return await self._fail(page, REASON_NO_SUBMIT, f"no submit/continue (url={page.url})")
                url_before = page.url
                await submit_btn.click()
                await settle(page)
                logger.info(f"[Portal Apply] Step {_step} clicked submit/continue; now at: {page.url}")
                if await self._confirmed_applied(page):
                    logger.info(f"[Portal Apply] Submission CONFIRMED for {page.url}")
                    return ApplyResult(status="applied", reason=REASON_OK)
                # If the page didn't transition, re-clicking would risk a double submit.
                if page.url == url_before:
                    return await self._fail(page, REASON_NOT_CONFIRMED, "page did not advance after click")

            return await self._fail(page, REASON_NOT_CONFIRMED, "could not confirm submission")
        except Exception as e:
            logger.error(f"[Portal Apply] Error: {e}")
            return await self._fail(page, REASON_ERROR, str(e))

    # ------------------------------------------------- Cutshort (B2: form engine)
    @staticmethod
    def _load_qa_pairs():
        """The Screener Q&A bank as [(question_key, answer)] for the fill
        engine. Never blocks the apply: on any problem we return [] and the
        form simply leaves those fields blank (never invented)."""
        try:
            from core.database import SessionLocal
            from models.qa_answer import QaAnswer
            db = SessionLocal()
            try:
                return [(q.question_key, q.answer) for q in db.query(QaAnswer).all()]
            finally:
                db.close()
        except Exception as e:
            logger.warning(f"[Cutshort] Q&A bank load failed: {e}")
            return []

    async def _apply_cutshort_on_page(self, page, cover_letter: str,
                                      resume_file: Optional[str]) -> ApplyResult:
        """B2: Cutshort applications are real forms (profile facts, resume
        upload, screener questions) — handed to the generic form engine,
        which fills from the Q&A bank, uploads the chosen resume, walks the
        steps, and (real mode only) submits. Dry-run stops at the submit step
        with a screenshot, same contract as the other portals."""
        import time as _t
        from engine.form_fill import run_form_fill

        try:
            body_low = (await page.inner_text("body"))[:3000].lower()
            if "already applied" in body_low or "withdraw application" in body_low:
                return ApplyResult(status="applied", reason=REASON_OK, detail="already applied")

            apply_btn = (
                await page.query_selector("button:has-text('Apply')")
                or await page.query_selector("a:has-text('Apply')")
            )
            if not apply_btn:
                return await self._fail(page, REASON_NO_APPLY_BUTTON,
                                        "no Apply button (job may be filled or require a profile upgrade)")

            await apply_btn.click()
            await settle(page)

            url = page.url.lower()
            if any(m in url for m in ("login", "signin", "sign-in", "auth", "register")):
                return await self._fail(page, REASON_NOT_LOGGED_IN, "Cutshort cookie missing or stale")

            try:
                await page.wait_for_selector("input, textarea, select", timeout=12000)
            except Exception:
                return await self._fail(page, REASON_NO_SUBMIT, "application form did not appear")

            shot_dir = os.path.join(settings.screenshot_dir, f"cutshort_{int(_t.time())}")
            fill = await run_form_fill(
                page,
                qa_pairs=self._load_qa_pairs(),
                resume_file=resume_file,
                dry_run=settings.apply_mode != "real",
                shot_dir=shot_dir,
                max_steps=6,
            )

            if fill.submit_clicked and fill.ok:
                return ApplyResult(status="applied", reason=REASON_OK,
                                   detail=f"submitted via form fill ({len(fill.filled)} field(s) filled)")
            if fill.ok and not fill.submit_clicked:
                # Dry-run stopped at the submit step.
                shot = await capture_failure(page, "dry_run_stop", settings.screenshot_dir)
                return ApplyResult(status="needs_manual_action", reason=REASON_OK,
                                   detail="DRY_RUN: stopped before submit", screenshot_path=shot)
            return await self._fail(page, "form_incomplete",
                                    f"{fill.reason}" + (f" | unmatched: {', '.join(fill.unmatched[:4])}" if fill.unmatched else ""))
        except Exception as e:
            logger.error(f"[Apply] Cutshort error: {e}")
            return await self._fail(page, REASON_ERROR, str(e))

    # Wrapper (back-compat / tests): status string out, browser lifecycle managed.
    async def apply_to_internshala(self, job_url: str, cover_letter: str) -> str:
        cookie_string = os.getenv("INTERNSHALA_COOKIE", "")
        page = await self.init_browser(cookie_string=cookie_string, domain=".internshala.com")
        try:
            await safe_goto(page, job_url)
            return (await self._apply_internshala_on_page(page, cover_letter)).status
        finally:
            await self.close()

    # ----------------------------------------------------------- Naukri (on page)
    async def _is_naukri_applied_confirmed(self, page) -> bool:
        """True if the page shows a Naukri 'Applied' confirmation."""
        selectors = [
            "text=Applied successfully", "text=You have applied", "text=Application submitted",
            "text=Not accepted", "text=Applied", ".applied-success", ".status-msg",
            "button:has-text('Applied')", "button:has-text('Withdraw')",
        ]
        for sel in selectors:
            try:
                el = await page.query_selector(sel)
                if el:
                    # Avoid false positive on passive 'Apply' button labels.
                    if sel.startswith("button"):
                        continue
                    return True
            except Exception:
                continue
        return False

    async def _apply_naukri_on_page(self, page, cover_letter: str) -> ApplyResult:
        try:
            if await self._is_naukri_applied_confirmed(page):
                return ApplyResult(status="applied", reason=REASON_OK, detail="already/confirmed applied")

            if not await self._is_logged_in(page):
                return await self._fail(page, REASON_NOT_LOGGED_IN, "refresh NAUKRI_COOKIE")

            external = await page.query_selector(
                "a[href*='careers.'], a[href*='career.'], a[href*='company'], "
                "a[href*='linkedin.com/jobs'], a:has-text('Company Website')"
            )
            if external:
                return await self._fail(page, REASON_EXTERNAL_REDIRECT, "external site apply")

            apply_btn = (
                await page.query_selector("button:has-text('Apply')")
                or await page.query_selector("#app_buttons .apply-button")
                or await page.query_selector("button.btn-primary:has-text('Apply')")
                or await page.query_selector("a[href*='application'], a:has-text('Apply')")
            )
            if not apply_btn:
                return await self._fail(page, REASON_NO_APPLY_BUTTON, "no apply button found")

            await apply_btn.click()
            await settle(page)

            submit_btn = (
                await page.query_selector("button:has-text('Send')")
                or await page.query_selector("button:has-text('Submit Application')")
                or await page.query_selector("button:has-text('Submit')")
                or await page.query_selector("button:has-text('Continue')")
                or await page.query_selector("input[type='submit']")
            )
            if not submit_btn:
                return await self._fail(page, REASON_NO_SUBMIT, "no final submit control found")

            if settings.apply_mode == "real":
                await submit_btn.click()
                await settle(page)
                if await self._is_naukri_applied_confirmed(page):
                    logger.info(f"[Naukri Apply] Submission CONFIRMED for {page.url}")
                    return ApplyResult(status="applied", reason=REASON_OK)
                return await self._fail(page, REASON_NOT_CONFIRMED, "could not confirm success (profile gate?)")

            logger.info("[Naukri Apply] DRY_RUN: skipped final submit.")
            shot = await capture_failure(page, "dry_run_stop", settings.screenshot_dir)
            return ApplyResult(status="needs_manual_action", reason=REASON_OK,
                               detail="DRY_RUN: skipped final submit", screenshot_path=shot)
        except Exception as e:
            logger.error(f"[Naukri Apply] Error: {e}")
            return await self._fail(page, REASON_ERROR, str(e))

    async def apply_to_naukri(self, job_url: str, cover_letter: str) -> str:
        cookie_string = os.getenv("NAUKRI_COOKIE", "")
        page = await self.init_browser(cookie_string=cookie_string, domain=".naukri.com")
        try:
            await safe_goto(page, job_url)
            return (await self._apply_naukri_on_page(page, cover_letter)).status
        finally:
            await self.close()
