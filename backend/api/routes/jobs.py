from fastapi import APIRouter, Depends, Query
from loguru import logger
from sqlalchemy.orm import Session
from core.config import settings
from core.database import get_db
from models.job import Job
from models.company import Company
from api.schemas import JobOut, JobListResponse
from engine.embeddings import embed_query
from engine.vecmath import SEMANTIC_SEARCH_FLOOR, cosine, normalize_semantic
from engine.maintenance import cleanup_stale_jobs

router = APIRouter(prefix="/jobs", tags=["Jobs"])

# Cap on the semantic search pass: only embed/rank the most recent N jobs that
# carry a vector (keeps a Feed search fast and bounded in RAM).
_SEMANTIC_SEARCH_MAX_JOBS = 5000
# How many semantic results to consider (merged after the exact-title hits).
_SEMANTIC_SEARCH_MAX_HITS = 100


def _base_query(db: Session, page_size: int, portal: str, min_score: float,
                applied: bool, job_type: str, include_duplicates: bool):
    """Filters that apply to BOTH the exact-text and the semantic search passes."""
    query = db.query(Job).join(Company, Job.company_id == Company.id)
    if portal:
        query = query.filter(Job.portal == portal)
    if min_score is not None:
        query = query.filter(Job.match_score >= min_score)
    if applied is not None:
        query = query.filter(Job.is_applied == applied)
    if job_type:
        query = query.filter(Job.job_type == job_type)
    if not include_duplicates:
        # Near-duplicate reposts (A2) are hidden by default so the same opening
        # doesn't fill the feed three times across portals.
        query = query.filter(Job.duplicate_of.is_(None))
    return query


def _to_out(db: Session, j: Job, matched_by: str = None) -> JobOut:
    comp = db.query(Company).filter(Company.id == j.company_id).first()
    return JobOut(
        id=j.id,
        portal=j.portal,
        title=j.title,
        company_name=comp.name if comp else "Unknown",
        location=j.location,
        salary_min=j.salary_min,
        salary_max=j.salary_max,
        description=j.description,
        url=j.url,
        job_type=j.job_type or "job",
        match_score=j.match_score,
        is_applied=j.is_applied,
        scraped_at=j.scraped_at,
        matched_by=matched_by,
    )


@router.delete("/cleanup")
def run_cleanup(db: Session = Depends(get_db)):
    """Manually triggers the stale-job cleanup (also runs weekly on schedule)."""
    result = cleanup_stale_jobs(db, now=None)
    return {"status": "ok", **result}


@router.get("", response_model=JobListResponse)
async def list_jobs(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    portal: str = Query(None),
    min_score: float = Query(None),
    applied: bool = Query(None),
    search: str = Query(None),
    job_type: str = Query(None),
    include_duplicates: bool = Query(False),
    db: Session = Depends(get_db)
):
    """Job Feed. `search` is HYBRID (A2): exact-title matches first, then — when
    the text search is thin — jobs ranked by embedding similarity to the query
    (semantic: "react frontend dev" finds "Frontend Engineer (React/TS)"). On any
    Ollama problem it degrades silently to exact-title search only.
    """
    text_jobs = None
    if search:
        text_query = _base_query(db, page_size, portal, min_score, applied, job_type, include_duplicates)
        text_jobs = (
            text_query.filter(Job.title.ilike(f"%{search}%"))
            .order_by(Job.match_score.desc().nullslast(), Job.scraped_at.desc())
            .all()
        )

    # No search: plain listing, unchanged from before.
    if not search:
        query = _base_query(db, page_size, portal, min_score, applied, job_type, include_duplicates)
        total = query.count()
        jobs = (
            query.order_by(Job.match_score.desc().nullslast(), Job.scraped_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
            .all()
        )
        return JobListResponse(
            total=total, page=page, page_size=page_size,
            jobs=[_to_out(db, j) for j in jobs],
        )

    # Semantic pass — only when the exact search is thin (fast path when it isn't).
    semantic_hits: list = []  # list of (Job, normalized_score)
    if text_jobs is not None and len(text_jobs) < page_size and settings.embedding_enabled:
        try:
            query_emb = await embed_query(search)
        except Exception as e:
            query_emb = None
            logger.debug(f"Query embedding failed — exact search only: {e}")
        if query_emb:
            try:
                candidates = (
                    _base_query(db, page_size, portal, min_score, applied, job_type, include_duplicates)
                    .filter(Job.embedding.isnot(None))
                    .order_by(Job.scraped_at.desc())
                    .limit(_SEMANTIC_SEARCH_MAX_JOBS)
                    .all()
                )
                text_ids = {j.id for j in text_jobs}
                for j in candidates:
                    if j.id in text_ids or not j.embedding:
                        continue
                    norm = normalize_semantic(cosine(query_emb, j.embedding))
                    if norm >= SEMANTIC_SEARCH_FLOOR:
                        semantic_hits.append((j, norm))
                semantic_hits.sort(key=lambda h: h[1], reverse=True)
                semantic_hits = semantic_hits[:_SEMANTIC_SEARCH_MAX_HITS]
            except Exception as e:
                logger.warning(f"Semantic search pass failed — exact search only: {e}")
                semantic_hits = []

    merged = [(j, "text") for j in text_jobs] + [(j, "semantic") for j, _ in semantic_hits]
    total = len(merged)
    page_items = merged[(page - 1) * page_size: page * page_size]
    return JobListResponse(
        total=total, page=page, page_size=page_size,
        jobs=[_to_out(db, j, mb) for j, mb in page_items],
    )
