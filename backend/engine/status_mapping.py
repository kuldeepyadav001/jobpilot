"""B1 — Auto Status Scanner: pure mapping/matching logic (no browser, no DB).

Portals expose application statuses in their own words. We map those words to
JobPilot's Kanban statuses and decide whether a portal reading should move a
card (forward moves yes; sideways/manual states protected; a portal
'rejected' is always trusted — it is the source of truth for the outcome).

Status vocabulary (verified against the portals' own docs):
  Internshala: Applied, Seen, Shortlisted, Interview, Selected, Rejected
  Naukri:      Applied / Application Sent / Application Viewed / Resume Viewed /
               Shortlisted / Not Shortlisted / Contacted by Email / Job Closed
"""
import re
import unicodedata
from typing import Optional, Tuple

# Ordered stages a portal can take an application through.
STAGE = {
    "applied": 0,
    "viewed": 1,
    "responded": 2,
    "interview": 3,
    "offer": 4,
}

# Portal phrase (lowercased, substring match, in priority order) -> status.
# Order matters: check "not shortlisted" BEFORE "shortlisted".
PORTAL_STATUS_MAP = {
    "internshala": [
        ("rejected", "rejected"),
        ("not selected", "rejected"),
        ("interview", "interview"),
        ("selected", "offer"),
        ("shortlist", "responded"),
        ("seen", "viewed"),
        ("applied", "applied"),
    ],
    "naukri": [
        ("not shortlisted", "rejected"),
        ("job closed", "rejected"),
        ("job expired", "rejected"),
        ("shortlist", "responded"),
        ("contacted", "responded"),
        ("resume viewed", "viewed"),
        ("application viewed", "viewed"),
        ("viewed", "viewed"),
        ("application sent", "applied"),
        ("applied", "applied"),
    ],
}


def map_portal_status(portal: str, raw_text: str) -> Tuple[Optional[str], str]:
    """Maps a portal's status text to (jobpilot_status, matched_phrase).

    Returns (None, raw) when the portal text is unrecognized — callers keep
    the card as-is and store the raw text in the alert note either way.
    """
    text = " ".join((raw_text or "").lower().split())
    rules = PORTAL_STATUS_MAP.get(portal, [])
    for phrase, status in rules:
        if phrase in text:
            return status, phrase
    return None, raw_text.strip()


def should_update(current: str, mapped: Optional[str]) -> bool:
    """Decides whether a portal reading may move a card from `current`.

    Rules (keep human state safe, let the portal be authoritative):
      * 'rejected' from the portal always wins (except when we already hold
        an 'offer' — a portal glitch must not nuke a real offer).
      * Staged statuses (applied→viewed→responded→interview→offer) only move
        FORWARD or sideways-never: mapped stage must be >= current stage.
      * Manual/system states (pending, needs_manual_action, failed) only yield
        to decisive portal signals: rejected, offer, or a forward move to
        'responded' or better (i.e. the employer actually did something).
    """
    if not mapped or mapped == current:
        return False
    if mapped == "rejected":
        return current != "offer"
    if current == "offer":
        return False
    cur_stage = STAGE.get(current)
    new_stage = STAGE.get(mapped)
    if cur_stage is not None and new_stage is not None:
        return new_stage >= cur_stage
    # current is a manual/system state (pending / needs_manual_action / failed)
    return new_stage is not None and new_stage >= STAGE["responded"]


def normalize_title(title: str) -> str:
    """Title -> comparable form: lowercase, ascii, no punctuation/digits,
    single-spaced. 'Python  Dev' == 'Python Dev'."""
    t = unicodedata.normalize("NFKD", title or "")
    t = t.encode("ascii", "ignore").decode("ascii").lower()
    t = re.sub(r"[^a-z]+", " ", t)
    return " ".join(t.split())


def extract_job_token(portal: str, url: str) -> str:
    """The portal's stable job id from a job URL — used to match a row in the
    portal's 'My Applications' list back to our Job row.

      Internshala: .../internships/python-internship-abc-12345.html  -> 'python-internship-abc-12345'
      Naukri:      .../jobdetails/python-...?nid=260720000212100     -> '260720000212100'
                   (no nid -> the /jobdetails/<slug> token as fallback)
    """
    url = (url or "").strip()
    if not url:
        return ""
    if portal == "naukri":
        m = re.search(r"[?&]nid=(\d+)", url)
        if m:
            return m.group(1)
        m = re.search(r"/jobdetails/([^/?#]+)", url)
        if m:
            return m.group(1)
        return ""
    # Internshala (and default): last path segment without .html
    path = re.sub(r"[?#].*$", "", url).rstrip("/")
    seg = path.split("/")[-1]
    return seg[:-5] if seg.endswith(".html") else seg
