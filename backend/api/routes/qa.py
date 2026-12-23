"""B2 — Screener Q&A bank: CRUD for once-answered screener questions.

The form auto-filler reads these (question + answer pairs) to fill portal
forms; the QA page manages them. Matching is normalized-key based, and the
filler never invents answers — a question that's not here is left blank and
reported as unmatched.
"""
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from core.database import get_db
from models.qa_answer import QaAnswer, normalize_question

router = APIRouter(prefix="/qa", tags=["Q&A Bank"])


class QaOut(BaseModel):
    id: int
    question: str
    answer: str
    updated_at: Optional[object] = None

    class Config:
        from_attributes = True


class QaIn(BaseModel):
    question: str = Field(min_length=3, max_length=500)
    answer: str = Field(min_length=1, max_length=2000)


@router.get("", response_model=List[QaOut])
def list_qa(db: Session = Depends(get_db)):
    return db.query(QaAnswer).order_by(QaAnswer.question_key).all()


@router.post("", response_model=QaOut, status_code=201)
def create_qa(payload: QaIn, db: Session = Depends(get_db)):
    key = normalize_question(payload.question)
    if not key:
        raise HTTPException(422, "Question must contain letters.")
    if db.query(QaAnswer).filter(QaAnswer.question_key == key).first():
        raise HTTPException(409, "That question already exists (edit it instead).")
    row = QaAnswer(question=payload.question.strip(), question_key=key,
                   answer=payload.answer.strip())
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


@router.put("/{qa_id}", response_model=QaOut)
def update_qa(qa_id: int, payload: QaIn, db: Session = Depends(get_db)):
    row = db.get(QaAnswer, qa_id)
    if not row:
        raise HTTPException(404, "Question not found.")
    key = normalize_question(payload.question)
    if not key:
        raise HTTPException(422, "Question must contain letters.")
    clash = (
        db.query(QaAnswer)
        .filter(QaAnswer.question_key == key, QaAnswer.id != qa_id)
        .first()
    )
    if clash:
        raise HTTPException(409, "Another question already normalizes to this one.")
    row.question = payload.question.strip()
    row.question_key = key
    row.answer = payload.answer.strip()
    db.commit()
    db.refresh(row)
    return row


@router.delete("/{qa_id}")
def delete_qa(qa_id: int, db: Session = Depends(get_db)):
    row = db.get(QaAnswer, qa_id)
    if not row:
        raise HTTPException(404, "Question not found.")
    db.delete(row)
    db.commit()
    return {"ok": True}
