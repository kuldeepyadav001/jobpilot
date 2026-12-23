"""B2 tests: Q&A bank — normalization, API CRUD, collisions."""
from models.qa_answer import normalize_question


def test_normalize_question():
    assert normalize_question("What is your Full Name?") == "what is your full name"
    assert normalize_question("  What   is   your    full name  !! ") == "what is your full name"
    assert normalize_question("Expected Salary (per annum)?") == "expected salary per annum"
    assert normalize_question("") == ""


def test_qa_api_crud(session):
    from api.routes.qa import list_qa, create_qa, update_qa, delete_qa, QaIn

    out = create_qa(QaIn(question="What is your full name?", answer="Kuldeep Yadav"), db=session)
    assert out.id is not None
    assert out.question_key == "what is your full name"

    # Duplicate (even re-worded) collides via the normalized key.
    try:
        create_qa(QaIn(question="WHAT IS YOUR FULL NAME", answer="x"), db=session)
        assert False, "expected 409"
    except Exception as e:
        assert "409" in str(e) or e.status_code == 409

    assert len(list_qa(db=session)) == 1

    updated = update_qa(out.id, QaIn(question="What is your full name?",
                                     answer="Kuldeep Y."), db=session)
    assert updated.answer == "Kuldeep Y."

    delete_qa(out.id, db=session)
    assert list_qa(db=session) == []


def test_qa_api_update_collision(session):
    from fastapi import HTTPException
    from api.routes.qa import create_qa, update_qa, QaIn

    a = create_qa(QaIn(question="When can you start?", answer="Immediately"), db=session)
    b = create_qa(QaIn(question="What is your notice period?", answer="0 days"), db=session)

    # Renaming B to A's question (normalized) must 409.
    try:
        update_qa(b.id, QaIn(question="When can you start?", answer="x"), db=session)
        assert False, "expected 409"
    except HTTPException as e:
        assert e.status_code == 409
