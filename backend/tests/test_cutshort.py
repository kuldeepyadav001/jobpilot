"""B2 tests: Cutshort — skill-slug mapping, salary parsing, registry wiring.
(The browser scrape/apply paths are live-tuned like B1; no unit harness.)"""
from scrapers.cutshort import CutshortScraper
from scrapers.registry import build_scraper, scraper_ids


def test_slug_for_known_keywords():
    s = CutshortScraper
    assert s.slug_for("python developer") == "python-jobs"
    assert s.slug_for("Python Developer") == "python-jobs"   # case-insensitive
    assert s.slug_for("backend developer") == "backend-developer-jobs"
    assert s.slug_for("full stack developer") == "fullstack-developer-jobs"
    assert s.slug_for("react developer") == "reactjs-jobs"
    assert s.slug_for("devops engineer") == "devops-jobs"
    assert s.slug_for("data science") == "datascience-jobs"
    assert s.slug_for("machine learning") == "machine-learning-jobs"


def test_slug_for_unknown_keyword_is_none_not_guessed():
    assert CutshortScraper.slug_for("chartered accountant") is None
    assert CutshortScraper.slug_for("") is None
    assert CutshortScraper.slug_for(None) is None


def test_parse_salary_lpa():
    assert CutshortScraper._parse_salary("Pune · 10 - 15 years · ₹50L - ₹70L / yr") == (5000000, 7000000)
    assert CutshortScraper._parse_salary("₹40L - ₹60L / yr") == (4000000, 6000000)


def test_parse_salary_abs_annual_and_k():
    # Apify docs: no suffix = absolute ANNUAL amount (₹800000 = ₹8 LPA)
    assert CutshortScraper._parse_salary("₹800000 - ₹1200000") == (800000, 1200000)
    assert CutshortScraper._parse_salary("₹15k - ₹25k") == (15000, 25000)


def test_parse_salary_none_when_absent():
    assert CutshortScraper._parse_salary("Remote · 3 - 5 years · Posted 1 Dec 2026") == (None, None)
    assert CutshortScraper._parse_salary("") == (None, None)
    assert CutshortScraper._parse_salary("Salary: Not disclosed") == (None, None)


def test_registry_includes_cutshort():
    assert "cutshort" in scraper_ids()
    scraper = build_scraper("cutshort")
    assert isinstance(scraper, CutshortScraper)
    assert scraper.portal == "cutshort"
    assert scraper.supports_jobs is True
    assert scraper.supports_internships is False
