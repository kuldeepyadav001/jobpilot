"""A2 semantic layer: embeddings, hybrid support, near-duplicate detection.

Design goals (low-RAM personal tool):
  * ONE model load per batch — Ollama's /api/embed takes a list of texts, so a
    whole scrape cycle is one model load; OLLAMA_KEEP_ALIVE then unloads it.
  * Graceful degradation — if Ollama is down or the model isn't pulled yet,
    everything falls back to the existing lexical matching. Nothing ever raises
    into the pipeline because of the semantic layer.
  * No heavy work while the browser runs — this module is only called in the
    pipeline's scoring step (browser already closed, LLM not loaded yet).
"""
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

import numpy as np
from loguru import logger
from sqlalchemy.orm import Session

from ai.ollama_client import OllamaClient
from core.config import settings
from engine.matcher import clean_text
from models.job import Job
from models.resume import Resume

# How much text to feed the embedder (title + JD). Keeps one batch of 16 well
# inside the model's context window.
_EMBED_CHAR_LIMIT = 4000
_EMBED_CHUNK_SIZE = 16

# How many recent candidate jobs to compare against when hunting near-dups.
_DEDUP_MAX_CANDIDATES = 5000


def embedding_text(title: str, description: Optional[str]) -> str:
    """Text that gets embedded for a job (or resume): cleaned + length-capped."""
    text = clean_text(f"{title or ''} {description or ''}")
    return text[:_EMBED_CHAR_LIMIT]


async def _embed_batched(client: OllamaClient, texts: List[str]) -> Optional[List[List[float]]]:
    """Embeds `texts` in chunks of _EMBED_CHUNK_SIZE (one model load per chunk).
    Returns None if any chunk fails (caller degrades to lexical)."""
    if not texts:
        return []
    out: List[List[float]] = []
    for i in range(0, len(texts), _EMBED_CHUNK_SIZE):
        chunk = texts[i:i + _EMBED_CHUNK_SIZE]
        result = await client.embed(chunk)
        if result is None:
            return None
        out.extend(result)
    return out


async def ensure_resume_embeddings(db: Session, resumes: Optional[List[Resume]] = None) -> int:
    """Embeds active resumes that have no vector yet (computed ONCE per resume,
    reused for every job). Returns how many were embedded."""
    if not settings.embedding_enabled:
        return 0
    resumes = resumes if resumes is not None else \
        db.query(Resume).filter(Resume.is_active == True).all()  # noqa: E712
    missing = [r for r in resumes if r.embedding is None and (r.parsed_text or r.tags)]
    if not missing:
        return 0

    client = OllamaClient()
    texts = [embedding_text(r.name, r.parsed_text or " ".join(r.tags or [])) for r in missing]
    vectors = await _embed_batched(client, texts)
    if vectors is None:
        return 0
    for resume, vec in zip(missing, vectors):
        resume.embedding = [float(x) for x in vec]
    db.commit()
    logger.info(f"[Embed] Embedded {len(missing)} resume(s) (one-time; reused for all jobs).")
    return len(missing)


async def embed_jobs(db: Session, jobs: List[Job]) -> int:
    """Embeds the given jobs that have no vector yet. Returns how many embedded."""
    if not settings.embedding_enabled or not jobs:
        return 0
    missing = [j for j in jobs if j.embedding is None]
    if not missing:
        return 0

    client = OllamaClient()
    texts = [embedding_text(j.title, j.description) for j in missing]
    vectors = await _embed_batched(client, texts)
    if vectors is None:
        return 0
    for job, vec in zip(missing, vectors):
        job.embedding = [float(x) for x in vec]
    db.commit()
    logger.info(f"[Embed] Embedded {len(missing)} job(s).")
    return len(missing)


def mark_duplicates(db: Session, jobs: List[Job]) -> int:
    """Flags near-duplicate reposts among `jobs` (and against recent existing
    jobs): cosine >= settings.duplicate_threshold between two jobs of the same
    job_type => the newer job gets duplicate_of = the older one's id.

    Comparison is a single numpy matmul per new job against the recent
    candidate set — cheap even for thousands of jobs. Returns # newly flagged.
    """
    if not settings.embedding_enabled or not jobs:
        return 0
    newly_embedded = [j for j in jobs if j.embedding is not None]
    if not newly_embedded:
        return 0

    window_start = datetime.now(timezone.utc) - timedelta(days=settings.duplicate_window_days)
    flagged = 0
    for job in newly_embedded:
        if job.duplicate_of is not None:
            continue
        candidates = (
            db.query(Job)
            .filter(Job.id != job.id)
            .filter(Job.duplicate_of.is_(None))
            .filter(Job.embedding.isnot(None))
            .filter(Job.job_type == (job.job_type or "job"))
            .filter(Job.scraped_at >= window_start)
            .order_by(Job.scraped_at.desc())
            .limit(_DEDUP_MAX_CANDIDATES)
            .all()
        )
        # Newly saved siblings from THIS scrape are already in `jobs` too; include
        # them so cross-portal reposts scraped in the same cycle get merged.
        existing_ids = {c.id for c in candidates}
        for sib in newly_embedded:
            if sib.id != job.id and sib.id not in existing_ids and sib.duplicate_of is None:
                candidates.append(sib)
                existing_ids.add(sib.id)

        # Python-side re-check: on SQLite (tests) a never-embedded job stores the
        # JSON string 'null', which IS NOT NULL matches — on Postgres it is a real
        # NULL. Either way, only rows with a real vector may be candidates.
        candidates = [c for c in candidates if c.embedding is not None]
        if not candidates:
            continue
        matrix = np.asarray([c.embedding for c in candidates], dtype=np.float64)
        norms = np.linalg.norm(matrix, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        q = np.asarray(job.embedding, dtype=np.float64)
        qn = np.linalg.norm(q)
        if qn == 0:
            continue
        sims = matrix @ q / (norms.flatten() * qn)
        best_idx = int(np.argmax(sims))
        best_sim = float(sims[best_idx])
        if best_sim >= settings.duplicate_threshold:
            canonical = candidates[best_idx]
            # Direction rule: a job is a repost of something OLDER (or from the
            # same scrape). If the best match is strictly newer, skip — that job's
            # own turn will point it at the older one. Keeps the canonical stable.
            if canonical.scraped_at and job.scraped_at and \
                    canonical.scraped_at > job.scraped_at:
                continue
            job.duplicate_of = canonical.id
            flagged += 1
            logger.info(
                f"[Dedup] '{job.title}' is a near-duplicate of job #{canonical.id} "
                f"('{canonical.title}') — cosine {best_sim:.3f} >= {settings.duplicate_threshold}."
            )
    if flagged:
        db.commit()
    return flagged


async def prepare_semantic_layer(db: Session) -> Dict[str, int]:
    """One pipeline step: embed missing resume vectors, embed new jobs, merge
    near-duplicates. Returns stats (and whether previously-scored jobs need a
    one-shot rescore onto the hybrid scale).

    Never raises — any Ollama failure just means "lexical only this run".
    """
    stats = {"resumes": 0, "jobs": 0, "duplicates": 0, "rescore_needed": 0}
    if not settings.embedding_enabled:
        return stats
    try:
        stats["resumes"] = await ensure_resume_embeddings(db)

        # Jobs to consider: everything missing a vector (new this scrape, or a
        # previously-scored job on the first run after this feature ships —
        # backfilled so the whole board is on one scale). Most recent first so a
        # big backfill never starves on ancient jobs.
        # NOTE: on SQLite (tests) a JSON None is stored as the string 'null', so
        # `embedding IS NULL` matches nothing there — the SQLite path scans
        # recent jobs and checks in Python instead.
        jobs_map: Dict[int, Job] = {}
        if db.get_bind().dialect.name == "sqlite":
            rows = (
                db.query(Job)
                .filter(Job.duplicate_of.is_(None))
                .order_by(Job.scraped_at.desc())
                .limit(3000)
                .all()
            )
            for j in rows:
                if j.embedding is None:
                    jobs_map[j.id] = j
        else:
            for j in (
                db.query(Job)
                .filter(Job.embedding.is_(None))
                .filter(Job.duplicate_of.is_(None))
                .order_by(Job.scraped_at.desc())
                .limit(3000)
                .all()
            ):
                jobs_map[j.id] = j
        jobs = list(jobs_map.values())

        if jobs:
            was_scored = {j.id: (j.match_score is not None) for j in jobs}
            stats["jobs"] = await embed_jobs(db, jobs)
            if stats["jobs"]:
                # A previously-scored job just got its first vector => its stored
                # lexical score is on the old scale. One-shot rescore fixes it.
                stats["rescore_needed"] = sum(1 for j in jobs if was_scored.get(j.id))
                stats["duplicates"] = mark_duplicates(db, jobs)

        if any(stats.values()):
            logger.info(f"[Embed] Semantic layer ready: {stats}")
        return stats
    except Exception as e:
        logger.exception(f"[Embed] Semantic layer step failed — continuing lexical-only: {e}")
        db.rollback()
        return {"resumes": 0, "jobs": 0, "duplicates": 0, "rescore_needed": 0}


async def embed_query(text: str) -> Optional[List[float]]:
    """Embeds a single search query (for Feed semantic search). None on any
    failure (search then falls back to exact-title matching only)."""
    if not settings.embedding_enabled or not (text or "").strip():
        return None
    client = OllamaClient()
    vectors = await client.embed([embedding_text(text, "")])
    if not vectors:
        return None
    return [float(x) for x in vectors[0]]
