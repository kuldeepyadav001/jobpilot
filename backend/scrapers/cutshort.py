"""B2 — Cutshort scraper (cutshort.io — the jobseeker board; cutshort.ai is
the employer product).

Cutshort has NO free-text search: it publishes a fixed catalogue of
skill/role pages (e.g. /jobs/python-jobs, /jobs/backend-developer-jobs,
/jobs/devops-jobs), each optionally combined with a city
(/jobs/python-jobs-in-pune, /jobs/remote-python-jobs). Browsing needs NO
login; APPLYING needs a session cookie (CUTSHORT_COOKIE).

Cards are server-side rendered and each card's text already contains the
job description, so no per-job detail fetch is needed (fast + light).
"""
import re
from typing import List, Optional, Tuple

from loguru import logger
from scrapers.base import BaseScraper, ScrapedJob


class CutshortScraper(BaseScraper):
    portal = "cutshort"
    supports_jobs = True
    supports_internships = False
    BASE_URL = "https://cutshort.io/jobs"

    # keyword -> Cutshort skill-page slug. Default SEARCH_KEYWORDS are all
    # covered; unknown keywords are skipped with a warning (never guessed).
    SKILL_SLUGS = {
        "python": "python-jobs",
        "python developer": "python-jobs",
        "python developer fresher": "python-jobs",
        "backend developer": "backend-developer-jobs",
        "backend": "backend-developer-jobs",
        "django developer": "python-jobs",
        "full stack developer": "fullstack-developer-jobs",
        "fullstack developer": "fullstack-developer-jobs",
        "full stack": "fullstack-developer-jobs",
        "frontend developer": "frontend-developer-jobs",
        "frontend": "frontend-developer-jobs",
        "react developer": "reactjs-jobs",
        "react": "reactjs-jobs",
        "java developer": "java-jobs",
        "java": "java-jobs",
        "spring boot developer": "java-jobs",
        "machine learning": "machine-learning-jobs",
        "machine learning engineer": "machine-learning-jobs",
        "ai engineer": "machine-learning-jobs",
        "data science": "datascience-jobs",
        "data scientist": "datascience-jobs",
        "devops engineer": "devops-jobs",
        "devops": "devops-jobs",
        "cloud engineer": "aws-jobs",
        "aws cloud engineer": "aws-jobs",
        "aws": "aws-jobs",
    }

    @classmethod
    def slug_for(cls, keyword: str) -> Optional[str]:
        return cls.SKILL_SLUGS.get((keyword or "").strip().lower())

    @staticmethod
    def _parse_salary(text: str) -> Tuple[Optional[int], Optional[int]]:
        """'₹50L - ₹70L / yr' -> (5000000, 7000000) — always ANNUAL ₹
        (matches the Naukri/Internshala annual convention). No suffix =
        absolute annual amount ('₹800000'); 'k' = thousands."""
        if not text:
            return None, None
        m = re.search(
            r"₹\s?(\d+(?:\.\d+)?)\s*([LlkK]?)\s*[-–—]\s*₹\s?(\d+(?:\.\d+)?)\s*([LlkK]?)",
            text)
        if not m:
            return None, None

        def val(num: str, unit: str) -> int:
            n = float(num)
            if unit.lower() == "l":
                n *= 100000
            elif unit.lower() == "k":
                n *= 1000
            return int(n)

        return val(m.group(1), m.group(2)), val(m.group(3), m.group(4))

    _CARD_JS = """() => {
        const out = [];
        const seen = new Set();
        const anchors = Array.from(document.querySelectorAll('a[href*="/job/"]'));
        for (const a of anchors) {
            const href = a.href || '';
            if (!/^https:\\/\\/cutshort\\.io\\/job\\//.test(href)) continue;
            if (seen.has(href)) continue;
            seen.add(href);
            // Walk up to the card container (the element carrying the meta
            // line 'City · X yrs · ₹.. · Posted ..').
            let el = a;
            for (let i = 0; i < 8 && el.parentElement; i++) {
                el = el.parentElement;
                const t = el.innerText || '';
                if (/Posted/.test(t) && t.indexOf('·') !== -1) break;
            }
            const text = (el.innerText || '').trim();
            const comp = el.querySelector('a[href*="/company/"]');
            // THE meta line has '·' separators (City · X yrs · ₹.. · Posted date).
            // The card also has an earlier 'Posted by <recruiter>' line — don't
            // match that one.
            const metaLine = (text.split('\\n').find(l => /Posted/.test(l) && l.indexOf('·') !== -1) || '').trim();
            const desc = text.slice(text.indexOf(metaLine) + metaLine.length).trim().slice(0, 3000);
            out.push({
                title: (a.innerText || '').trim(),
                href: href,
                company: comp ? (comp.innerText || '').trim() : '',
                meta: metaLine,
                desc: desc,
            });
        }
        return out;
    }"""

    async def scrape(self, keyword: str, location: Optional[str] = None,
                     max_results: int = 20, enrich: bool = True,
                     skip_urls: Optional[set] = None, job_type: str = "job",
                     **kwargs) -> List[ScrapedJob]:
        slug = self.slug_for(keyword)
        if not slug:
            logger.warning(f"[Cutshort] No skill page for keyword '{keyword}' — "
                           f"skipped (add a mapping in CutshortScraper.SKILL_SLUGS).")
            return []

        page = await self.init_browser()  # public board: no cookie needed
        try:
            url = f"{self.BASE_URL}/{slug}"
            logger.info(f"[Cutshort] Scraping '{keyword}' via {url}")
            await page.goto(url, wait_until="domcontentloaded", timeout=45000)
            await page.wait_for_timeout(2000)  # SSR page — brief settle only
            raw = await page.evaluate(self._CARD_JS)
        finally:
            if self.close_browser_on_scrape:
                await self.close()

        skip = skip_urls or set()
        jobs: List[ScrapedJob] = []
        for card in raw:
            if card.get("href") in skip:
                continue
            if len(jobs) >= max_results:
                break
            meta = card.get("meta", "")
            # 'Pune · 10 - 15 years · ₹50L - ₹70L / yr · Posted 17 Dec 2026'
            parts = [p.strip() for p in meta.split("·")]
            loc = parts[0] if parts else None
            sal_min, sal_max = self._parse_salary(meta)
            exp = next((p for p in parts if re.search(r"\d+\s*-\s*\d+\s*years?", p)), "")
            desc = card.get("desc", "")
            if exp:
                desc = f"Experience: {exp}.\n{desc}"
            title = card.get("title", "").strip()
            company = card.get("company", "").strip() or "Cutshort Employer"
            jobs.append(ScrapedJob(
                portal=self.portal,
                title=title,
                company_name=company,
                location=loc,
                salary_min=sal_min,
                salary_max=sal_max,
                description=desc[:3000] or None,
                url=card["href"],
                job_type="job",
            ))
        logger.info(f"[Cutshort] '{keyword}': {len(raw)} cards, {len(jobs)} new (cap {max_results}).")
        return jobs
