from sqlalchemy import Column, Integer, String, Text, Float, Boolean, DateTime, ForeignKey, JSON, ARRAY
from sqlalchemy.sql import func
from core.database import Base

# Embedding vector: native float8[] on Postgres; JSON array on SQLite (tests only).
EMBEDDING_TYPE = ARRAY(Float).with_variant(JSON(), "sqlite")


class Job(Base):
    __tablename__ = "jobs"

    id = Column(Integer, primary_key=True, index=True)
    portal = Column(String(50), nullable=False, index=True)  # internshala / naukri
    title = Column(String(500), nullable=False)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    location = Column(String(255), nullable=True)
    salary_min = Column(Integer, nullable=True)
    salary_max = Column(Integer, nullable=True)
    description = Column(Text, nullable=True)
    job_type = Column(String(20), default="job", index=True)  # "job" | "internship"
    url = Column(String(1000), unique=True, nullable=False)
    scraped_at = Column(DateTime(timezone=True), server_default=func.now())
    match_score = Column(Float, nullable=True, index=True)
    is_applied = Column(Boolean, default=False, index=True)
    is_blacklisted = Column(Boolean, default=False)
    # A2 semantic layer: embedding of title+description (nomic-embed-text, 768-dim).
    embedding = Column(EMBEDDING_TYPE, nullable=True)
    # Near-duplicate repost: set to the id of the canonical job this one is a
    # repost of. Duplicate jobs are hidden from the Feed and never auto-applied.
    duplicate_of = Column(Integer, ForeignKey("jobs.id"), nullable=True, index=True)