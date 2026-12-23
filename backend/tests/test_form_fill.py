"""B2 tests: form auto-fill pure logic — label→answer resolution,
button classification, result serialization. (The browser-walking part is
live-tuned like B1 and deliberately has no unit harness.)"""
from engine.form_fill import (
    FillResult, classify_button, resolve_answer,
)

QA = [
    ("what is your full name", "Kuldeep Yadav"),
    ("what is your email address", "kuldeep@example.com"),
    ("what is your phone number", "+91 98765 43210"),
    ("what is your expected salary", "6 LPA"),
    ("when can you start", "Immediately"),
    ("why are you interested in this role", "I enjoy building backend systems with Python and FastAPI."),
]


def test_profile_facts_resolved_from_bank():
    assert resolve_answer("Full Name", QA) == ("name", "Kuldeep Yadav")
    assert resolve_answer("Email Address", QA)[1] == "kuldeep@example.com"
    assert resolve_answer("Mobile Number", QA)[1] == "+91 98765 43210"
    assert resolve_answer("Expected CTC", QA) == ("salary", "6 LPA")
    assert resolve_answer("When can you start?", QA)[0] == "availability"


def test_profile_fact_without_answer_falls_through():
    """Label says 'qualification' but the user never answered that canonical
    question -> no answer, not a guess."""
    assert resolve_answer("Highest Qualification", QA) is None


def test_custom_qa_exact_and_paraphrase():
    assert resolve_answer("Why are you interested in this role", QA)[0] == "custom"
    assert resolve_answer("Why are you interested in this role?", QA)[1].startswith("I enjoy")
    # Token-overlap paraphrase match (re-ordered words still hit).
    assert resolve_answer(
        "Tell us why you are interested in this role and what you bring", QA)[0] == "custom"


def test_overlap_thresholds():
    """A label sharing only a few words with a question must NOT match it;
    a near-paraphrase (>=80% of the question's words) must. (Labels that hit
    the PROFILE keywords — 'total experience' etc. — match via that path,
    which is the desired behavior.)"""
    qa = [("what is your total experience in years", "5")]
    # profile keyword path
    assert resolve_answer("Total Experience", qa) == ("experience", "5")
    # unrelated label -> nothing, never invented
    assert resolve_answer("Favorite Programming Language", qa) is None
    # near-paraphrase (all question words present)
    assert resolve_answer("What is your total experience in years overall", qa)[1] == "5"
    # token overlap just under the 80% bar, and no profile keyword
    qa2 = [("why are you interested in working with big data pipelines", "It's fun")]
    assert resolve_answer("Why are you interested in data", qa2) is None
    assert resolve_answer("Why are you interested in working with big data pipelines today",
                          qa2)[1] == "It's fun"


def test_unmatched_label_yields_none():
    assert resolve_answer("Favorite color", QA) is None
    assert resolve_answer("", QA) is None
    assert resolve_answer(None, QA) is None


def test_no_answers_never_invents():
    assert resolve_answer("Full Name", []) is None
    assert resolve_answer("Email", []) is None


def test_classify_buttons():
    assert classify_button("Continue", False) == "next"
    assert classify_button("Save and Continue", False) == "next"
    assert classify_button("Submit", False) == "submit"
    assert classify_button("Apply Now", False) == "submit"
    assert classify_button("Submit Application", True) == "submit"
    assert classify_button("Save", False) is None
    assert classify_button("Cancel", False) is None
    assert classify_button("", False) is None
    # A bare 'Apply' link (job-page navigation) must NOT count as submit.
    assert classify_button("Apply", False) is None
    assert classify_button("Apply", True) == "submit"


def test_fill_result_serialization():
    r = FillResult(ok=False, reason="no form", steps=1, unmatched=["Favorite color"])
    d = r.to_dict()
    assert d["ok"] is False and d["reason"] == "no form"
    assert d["unmatched"] == ["Favorite color"]
    assert d["submit_clicked"] is False
