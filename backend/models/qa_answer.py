import re
import unicodedata
from sqlalchemy import Column, Integer, String, Text, DateTime
from sqlalchemy.sql import func
from core.database import Base


def normalize_question(text: str) -> str:
    """Question -> stable key: lowercase, ascii, no punctuation/digits,
    single-spaced, capped. 'What is your Full Name?' == 'what is your name'
    (close enough for matching; exact equality on this key = same question)."""
    t = unicodedata.normalize("NFKD", text or "")
    t = t.encode("ascii", "ignore").decode("ascii").lower()
    t = re.sub(r"[^a-z]+", " ", t)
    t = " ".join(t.split())
    return t[:300]


class QaAnswer(Base):
    """B2 — Screener Q&A bank: answer a screener question ONCE, reuse it on
    every form. Also the source of profile facts (name / email / phone /
    expected salary / availability…) the form auto-filler uses.

    The filler NEVER invents answers: no match in this bank => the field is
    left blank and reported as unmatched.
    """
    __tablename__ = "qa_answers"

    id = Column(Integer, primary_key=True, index=True)
    question = Column(String(500), nullable=False)
    question_key = Column(String(300), nullable=False, unique=True, index=True)
    answer = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(),
                        onupdate=func.now())
