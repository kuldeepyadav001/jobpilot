# JobPilot — Roadmap & Tracking

> Single source of truth for what's next. Update the checkboxes as batches land.
> Principles: **low-RAM-first** (one heavy thing in RAM at a time), **tech only as
> needed**, **honest applies** (never falsely mark applied), **local/private**.

## Standing rules
- No push without explicit per-batch approval (local commit first, then ask).
- Frontend changes = **useful structure / options / pages, only when actually
  needed** (NOT a visual redesign). Reuse the existing flat design system.
- **New features** (Phase B) are built **after** all Phase A improvements land.

---

## PHASE A — Updates & Improvements (do first, in order)
Fix + strengthen what already exists. No new user-facing features yet.

### A1. Automation reliability layer  — the "clicks & checks" fix  [DONE — local]
Why: applies were slow/flaky — blind `wait_for_timeout` sleeps, the browser was
launched twice per job (detect then apply), fragile hardcoded selectors, and no
diagnostics when something failed (no screenshot, no reason).
- [x] `engine/browser_actions.py` (new): `ApplyResult` + reason codes/labels,
      `safe_goto` (+`networkidle`), `settle` (wait-for-quiet instead of fixed sleep),
      `wait_visible`, `jitter`, `looks_like_recaptcha`, `capture_failure` (screenshot).
- [x] `engine/apply.py`: **one browser per apply** — `run_apply()` does detect +
      apply on the SAME page (no double launch / re-navigation). Every fixed sleep
      → condition wait. Structured `reason` + screenshot on every non-"applied"
      outcome. reCAPTCHA guard. `_confirmed_applied` / `_is_naukri_applied_confirmed`
      kept unchanged (unit-tested); public methods kept as thin wrappers.
- [x] `application_service.py`: uses the single-session path; stores
      `failure_reason` + `screenshot_path` on the Application record.
- [x] `models/application.py` + migration `c5e7f9a1b3d5`: add `failure_reason`,
      `screenshot_path`.
- [x] `core/config.py`: `screenshot_dir` (default `/app/screenshots`).
- [x] `api/main.py`: serve screenshots at `/screenshots/*` (mounted before the SPA
      catch-all).
- [x] `docker-compose.yml`: screenshots volume (persisted + viewable on the host).
- [x] Frontend (Kanban detail): shows **why** a job is "needs action" (reason label)
      + a **view-screenshot** link.
- [x] `.gitignore`: `backend/screenshots/` (never commit screenshots).
Note: the draft's separate `safe_click`/`safe_fill` retry wrappers were NOT added —
the click/fill logic stays in apply.py and now uses `settle` + the reason/screenshot
layer. Revisit retry-wrappers only if a specific portal needs them.

### A2. Semantic search + dedup  (reuse Ollama — no new tech)  [DONE — local]
Why: matching was lexical-only (TF-IDF + keywords) → missed paraphrases; the feed
showed cross-portal reposts 3×.
- [x] `nomic-embed-text` (274MB) in the existing Ollama container — AUTO-PULLED
      on first pipeline run; `OllamaClient.embed()` (batched /api/embed, one model
      load per batch; OLLAMA_KEEP_ALIVE unloads it after 30s).
- [x] Job + resume embeddings as native Postgres `float8[]`
      (`ARRAY(Float).with_variant(JSON(), "sqlite")` for the migration test).
      Migration `d6f8a0b2c4e1` (head) + `jobs.duplicate_of` self-FK.
- [x] **Hybrid score** = 60% lexical (existing, unchanged) + 40% embedding cosine
      (window 0.30–0.70 → 0–100). If either vector is missing (Ollama down, model
      not pulled, legacy rows) the score is EXACTLY the old lexical one — the
      semantic layer can never make matching worse. Resume vectors computed ONCE,
      reused for all jobs.
- [x] Pipeline step 2: embed resumes + jobs missing vectors (batched, ≤3000/run,
      most recent first) → one-shot rescore of previously-scored jobs so the whole
      board is on one scale. Runs between scrape (browser closed) and LLM — never
      both heavy things in RAM at once.
- [x] **Near-duplicate merge**: cosine ≥ 0.92, same job_type, 45-day window,
      newer→older direction rule. Duplicates: hidden from Feed by default
      (`include_duplicates=true` to show), NEVER auto-applied to.
- [x] Frontend (needed option): Feed search is now semantic (exact-title hits
      first, then embedding-ranked hits with a "semantic" badge); subtitle notes
      reposts are auto-hidden.
- [x] Kill switch: `EMBEDDING_ENABLED=false` in .env → pure lexical everywhere.
- [x] Tests: 4 new matcher tests + 7 embedding/dedup tests + migration head update.
      End-to-end smoke vs a fake Ollama proved: embed→score→dedup→search→hiding.
Note: SQLite stores JSON None as the string 'null' (SQLAlchemy behavior) so
`embedding IS NULL` matches nothing there — the SQLite path (tests only) scans in
Python; Postgres (prod) uses the real NULL fast path.

### A4. Live progress + Stop  (the "command center" pass)  [DONE — local]
Why (user): the UI didn't tell WHAT it was doing per job (letters "only show
how many"), submissions weren't visible live, there was NO way to stop a run
once started, and the Pipeline page was "just columns".
- [x] **Stop button (cooperative cancel)**: `POST /pipeline/stop` sets a flag;
      the pipeline checks it between keyword scrapes (scraper loop), between
      phases, and between cover letters / applications — never mid-browser.
      Run ends in history as **Stopped** with stats so far.
- [x] **Live activity feed**: bounded in-memory event log (300 lines) written by
      the pipeline — scrape progress, "Cover letter (2/5): Job ✓",
      "Applied: Job (portal) ✓", "Job: needs action — recaptcha ⚠", "Apply pass
      done: N applied…" — exposed on `/pipeline/status` (last 100).
- [x] **LiveRunPanel** component (new): shown on the **Pipeline** page +
      **Settings** while a run is active — phase stepper (Scrape→Embed→Score→
      Letters→Apply→Emails), current step, elapsed time, live event feed
      (color-coded by kind), today's per-portal apply counts vs cap, and a
      two-click-confirm **Stop** button. Polls every 3s.
- [x] **Live Kanban**: board auto-refreshes every 5s while a run is active —
      new Applied/Needs-Action cards appear as the run creates them (with
      reason + screenshot from A1).
- [x] **Dry-run fix**: in `dry_run` mode the pipeline no longer loads the LLM
      to write cover letters that will never be sent (placeholder letter,
      straight to the portal step → stop before submit → screenshot). Dry runs
      are faster and never heat the machine with the LLM.
- [x] Runs page: "Stopped" status (style + filter). Status route also reports
      stopped runs in the fresh-process fallback.

### A3. Run history + persisted run-state  [DONE — local]
Why: run state was in-memory → lost on restart; no history of past runs.
- [x] `pipeline_runs` table (id, trigger, status, started_at, finished_at,
      last_step, stats JSON, error) + migration `e7a9c1d3f5b2` (head).
- [x] Written by the pipeline itself: row opened at cycle start, finished on
      success/error; step label persisted (throttled ~10s); stats accumulated
      (scraped saved/enriched, embedded, duplicates merged, rescored, scored,
      applied/needs_manual/failed, emails, apply-skipped gate).
- [x] Crash safety: startup hook marks any leftover 'running' row 'interrupted'
      (a fresh process can never have a live run).
- [x] API: `GET /pipeline/runs` (paginated, status filter, newest first);
      `/pipeline/status` falls back to the last persisted run on a fresh process
      (restart no longer blanks the last-run info).
- [x] Frontend (needed page): **Run History** — when, duration, trigger
      (manual/scheduled), status (running pulses + auto-refresh 5s, success,
      error, interrupted), what it did (stat chips), last step, error; status
      filter + pagination; empty state links to Settings.
- [x] Bonus (light): per-run stats surface in Run History (the Analytics page
      keeps its snapshot-based charts — no wiring needed; revisit if asked).
- [x] Also: per-job heartbeat + step through BOTH apply passes (letters +
      submit) so the 10-min stale detector can't false-alarm on a long apply.

---

## PHASE B — New Features (AFTER all Phase A is done)

Order follows the user's feature list (status scanner first — "start it" given).

### B1. Auto Status Scanner  [DONE — local]
Why (user): after applying, the Kanban stopped at "Applied" — nobody told him
the portal shortlisted/rejected him. The scanner closes that loop.
- [x] Daily cron (STATUS_SCAN_TIME, default 18:00) + manual trigger
      (Settings button / `POST /pipeline/status-scan`). READ-ONLY — it never
      clicks apply/submit.
- [x] Per portal with a session cookie: opens the My-Applications page
      (Internshala `/account/my_applications/`, Naukri Application Status page)
      in one headless Chromium (same cookie injection as the apply engine),
      parses the listed applications (tolerant anchor-href + status-phrase
      extraction; zero-row pages save a debug screenshot for tuning).
- [x] Status vocabulary verified against portal docs (Internshala:
      Applied/Seen/Shortlisted/Interview/Selected/Rejected; Naukri:
      Applied/Sent/Viewed/Resume Viewed/Shortlisted/Not Shortlisted/
      Contacted/Job Closed) → mapped to our Kanban statuses.
- [x] Safe move rules (`should_update`): forward moves only; a portal
      "rejected" is trusted (portal is truth) except it can't nuke an offer;
      manual states (needs_manual_action/pending/failed) only yield to
      decisive signals (responded-or-better / offer / rejected).
- [x] Every change → `status_history` audit row (trigger="auto") + an **Alert**
      (new `alerts` table, migration `c8d9e0f1a2b3`) + a live-feed line.
- [x] UI: **Alerts** page (list, mark read / mark all) + topbar badge with
      live unread count + sidebar nav item. Scan shows in the LiveRunPanel
      (`run_kind="status_scan"` — no phases/caps, Stop works) and in Run
      History as a "Status scan" trigger.

### B2. Screener Q&A bank + full form auto-fill + first new platform  [DONE — local]
- [x] `qa_answers` table (migration `f5a6b7c8d9e0`, normalized `question_key`
      unique) + **Screener Q&A** page (add/edit/delete, standard-set starter
      templates) + API (`/api/qa`).
- [x] **Generic full-form auto-fill engine** (`engine/form_fill.py`,
      portal-agnostic): collects visible fields + their labels (label[for],
      wrapping label, aria-label, placeholder, preceding text); resolves each
      to an answer — profile facts (name/email/phone/location/salary/
      experience/availability/qualification) by keyword from the Q&A bank's
      canonical questions, then the user's own questions (exact, then
      >=80% token-overlap paraphrase); **never invents** — unmatched fields
      stay blank and are reported. Fills text/selects/radios/checkboxes
      (native setters + events so React portals accept them), uploads the
      chosen resume, walks Continue/Next steps (capped at 6), and the submit
      button — clicked only in REAL mode (dry-run stops at submit +
      screenshot). Every step screenshotted; FillResult feeds the same
      applied/needs_manual_action/failed contract as A1.
- [x] **Cutshort** (user's choice). Board is cutshort.io (cutshort.ai is the
      employer product). NO free-text search — a fixed catalogue of skill pages
      (/jobs/python-jobs, /jobs/backend-developer-jobs, /jobs/devops-jobs, …);
      keywords map to slugs (unknown keywords skip with a warning, never
      guessed). Browsing is public (no cookie); each SSR card already carries
      the skills + description, so no per-job detail fetch. Salary parsed as
      annual ₹ (₹50L → 5,000,000). **Live-verified in the sandbox**: parsed 50
      real cards from /jobs/python-jobs (titles, companies, cities, salaries,
      experience). Wired into the one-browser scrape loop (stop-aware), the
      registry, session-check, cookie-health, Feed filter.
- [x] Apply flow: `engine/apply.py` dispatches cutshort → click Apply →
      wait for the form → the generic form engine (Q&A bank + resume upload +
      multi-step + dry-run stop). No CUTSHORT_COOKIE → clean needs_manual
      "cookie missing" instead of a browser detour.
- Remaining for a future batch: TimesJobs / Shine / Wellfound.
  LinkedIn/Indeed/Glassdoor: NO.

### B3. Tailored resume + ATS check
- [ ] Per-JD resume generated via the on-demand LLM → render HTML→PDF.
- [ ] **ATS verification** of the resume PDF text layer (parseable + contact +
      keyword coverage) before applying.
- [ ] Frontend: tailored-resume preview.

### B4. Polish / differentiators (as needed)
- [ ] Semantic email-response classification (replace regex) — if recall suffers.
- [ ] Cover-letter **approval gate** + a "reviewer" pass (research company, critique).
- [ ] Interview-prep button (likely questions, on-demand LLM).
- [ ] Skill-gap analysis + ATS score **breakdown** (why a score, per section).
- [ ] CSV export.
- [ ] `playwright-stealth` + human-like jitter — **only if** we see bot-blocking.
- [ ] Telegram/email push alerts.

---

## Deliberately NOT doing (complexity / doesn't fit a local 8GB personal tool)
- Celery/Redis task queue (in-process asyncio + persisted run history is enough).
- pgvector extension (native `float8[]` + Python/numpy cosine is enough at this scale).
- Parallel multi-Chrome apply (conflicts with low-RAM; sequential + fast waits win).
- Runs-while-laptop-closed via CI/cron (local Docker is fine for personal use).
- Cloud LLM / API keys (keep local + private; can revisit as an option later).

---

## Log (batch → commit)
| Batch | Description | Commit | Status |
|---|---|---|---|
| A1 | Automation reliability layer | `822810c` | ✅ pushed (`49a67c8`) |
| A2 | Semantic search + dedup | `226a5c8` | ✅ pushed |
| A3 | Run history + persisted run-state | `1057dc3` | ✅ pushed |
| A4 | Live progress + Stop | `ce046e0` | ✅ pushed |
| B1 | Auto Status Scanner (portal status → Kanban + alerts) | _pending_ | 🔨 built locally (tests green) |
| B2 | Q&A bank + form auto-fill + first platform (Cutshort) | `eb6777b` + _pending_ | 🔨 built locally (tests green, scraper live-verified) |
| B3 | Tailored resume + ATS check | _pending_ | ⬜ |
| B4 | Polish / differentiators | _pending_ | ⬜ |
