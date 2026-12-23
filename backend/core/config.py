from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Database
    database_url: str

    # App
    environment: str = "development"
    secret_key: str

    # Email
    email_address: str = ""
    email_app_password: str = ""
    imap_server: str = "imap.gmail.com"
    imap_port: int = 993
    smtp_server: str = "smtp.gmail.com"
    smtp_port: int = 587

    # Ollama
    ollama_base_url: str = "http://ollama:11434"
    ollama_model: str = "qwen2.5:1.5b"
    # SEMANTIC LAYER (A2): small embedding model for hybrid matching + near-dup
    # detection. It is AUTO-PULLED by the Ollama container on first use (~274MB
    # one-time download) and — like the LLM — lives on disk, loaded only for the
    # embed step (OLLAMA_KEEP_ALIVE unloads it 30s later), so the browser and the
    # embedder are never both in RAM at once.
    embedding_model: str = "nomic-embed-text"
    # Kill switch: when false the pipeline/search skip embedding entirely and
    # matching degrades to the pure-lexical score (old behavior).
    embedding_enabled: bool = True
    # Weight of the semantic (embedding cosine) term in the hybrid match score.
    # The rest is the existing lexical score (keyword coverage + TF-IDF + title).
    semantic_weight: float = 0.40
    # Near-duplicate (repost) detection: raw cosine >= this between two job
    # embeddings of the same job_type => the newer one is flagged as a duplicate
    # (hidden from the Feed, never auto-applied to).
    duplicate_threshold: float = 0.92
    # Only compare new jobs against jobs scraped within this many days (keeps the
    # duplicate check cheap; older jobs are pruned by the weekly cleanup anyway).
    duplicate_window_days: int = 45
    # Where apply-failure screenshots are saved (viewable in the UI + on the host).
    # In Docker this is /app/screenshots (mounted as a volume, see docker-compose.yml).
    screenshot_dir: str = "/app/screenshots"

    # Candidate identity — used in cover-letter signatures. Never hardcode personal data.
    candidate_name: str = ""

    # APPLY GATE (how "one click, everything done" behaves)
    #   apply_mode = 'real'     -> manual run REALLY submits applications (email/portal)
    #   apply_mode = 'dry_run'  -> manual run does everything EXCEPT the final submit (safe)
    #   IMPORTANT: the "shown as Applied but not actually on the portal" symptom is
    #   exactly because this is left at 'dry_run' — set to 'real' to truly submit.
    apply_mode: str = "dry_run"
    #   auto_apply = true       -> the scheduled 6-hourly run ALSO submits applications
    #   auto_apply = false      -> scheduled run only scrapes+serves+scores+scans; never applies.
    #                              (Recommended: keep false; you trigger applies yourself.)
    auto_apply: bool = False

    # Scraping
    # match_score_threshold is now a soft FLOOR: jobs scoring below this are skipped.
    # Leave at 0 to disable the floor and apply to the top-N instead (recommended while
    # the score scale is uncalibrated). A too-high value quietly blocks all applies.
    match_score_threshold: int = 0
    scheduler_interval_hours: int = 6
    # Broad keywords: cast a wide net across the user's resume roles.
    search_keywords: str = (
        "python developer, backend developer, full stack developer, java developer, "
        "frontend developer, react developer, machine learning, ai engineer, "
        "devops engineer, cloud engineer"
    )
    # Tighter, Naukri-optimized keywords. Naukri fuzzy-matches poorly on long/generic
    # terms (e.g. it returned 0 for 'devops engineer', and sales jobs for 'cloud
    # engineer'). Short, precise role terms work far better. Leave empty to fall
    # back to SEARCH_KEYWORDS.
    naukri_keywords: str = (
        "python developer, backend developer, full stack developer, java developer, "
        "react developer, frontend developer, machine learning, data science, "
        "devops engineer, aws cloud engineer"
    )
    # How many highest-scoring jobs to target per apply cycle. Raise this to
    # MAXIMISE applications (a student can't afford to be choosy). Capped each day
    # by daily_apply_cap per portal.
    apply_target_count: int = 10
    # Max REAL applications per portal per day (rate-limit safety). Raise to apply
    # to more jobs; keep high enough that the daily cap never throttles you.
    daily_apply_cap: int = 25
    # Where to scrape (used by the pipeline; overrides the old hardcoded "remote").
    search_location: str = "remote"
    # How many cards to pull per portal per keyword in one scrape cycle.
    max_per_portal: int = 5
    # B1 — Auto Status Scanner: daily cron (HH:MM, server tz) that re-reads the
    # portals' My-Applications pages and moves the Kanban cards for any status
    # changes (viewed / shortlisted / interview / rejected …). Read-only — it
    # never applies or submits anything. Manual trigger: the UI / POST
    # /pipeline/status-scan.
    status_scan_enabled: bool = True
    status_scan_time: str = "18:00"

    # Which Internshala sections to scrape. Comma list of any of: jobs, internships.
    #   jobs         -> only  /jobs/{kw}-jobs          (annual salary)
    #   internships  -> only /internships/{kw}-internships (monthly stipend)
    #   jobs,internships -> both, tagged job_type separately.
    # Keep only the one you want to keep the two sections fully separate.
    scrape_types: str = "jobs,internships"

    # "GOOD PAY" preference: skip jobs whose known salary_min is below this (yearly).
    # 0 = off (accept any known salary). Jobs with UNKNOWN salary are kept (can't judge)
    # but outranked by known-paid jobs so the best offers surface first.
    min_salary: int = 0

    # JOB CLEANUP: prune stale, never-applied jobs automatically so the DB doesn't
    # fill up. Jobs older than job_retention_days that were never applied (and not
    # referenced by any application) are removed each week.
    job_cleanup_enabled: bool = True
    job_retention_days: int = 30

    model_config = SettingsConfigDict(env_file=".env", case_sensitive=False, extra="ignore", env_prefix="")


settings = Settings()