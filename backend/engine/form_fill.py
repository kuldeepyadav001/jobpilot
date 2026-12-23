"""B2 — Generic full-form auto-fill engine (portal-agnostic).

Used by the new platforms (Cutshort / Foundit / …) and reusable anywhere a
job portal shows a real application form. Strategy:

  1. Collect the visible form fields (inputs, textareas, selects, radio
     groups) and their LABELS (label[for], wrapping label, placeholder,
     aria-label, or the text sitting right before the field).
  2. Resolve each label to an answer:
       a) PROFILE FACTS (name / email / phone / location / salary /
          experience / availability / qualification) matched by keyword,
          answered from the Q&A bank's canonical questions;
       b) the user's OWN Q&A questions (normalized exact, then
          containment) — their words win;
       c) nothing matches => the field is LEFT BLANK and reported as
          unmatched. We NEVER invent an answer.
  3. Fill (native input setters + event dispatch, so React/Next portals
     accept the values), upload the chosen resume into the file input,
     then walk the wizard: Continue/Next steps (capped), and the submit
     button — clicked only in REAL mode. Dry-run stops at the submit step
     with a screenshot.

Every step is screenshotted (shot_dir) and the result is a FillResult the
caller records as applied / needs_manual_action / failed with a reason —
same contract as the A1 apply engine.
"""
import os
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from loguru import logger

# --- pure logic (unit-tested, no browser) -------------------------------------


def _norm(text: str) -> str:
    t = unicodedata.normalize("NFKD", text or "")
    t = t.encode("ascii", "ignore").decode("ascii").lower()
    t = re.sub(r"[^a-z0-9]+", " ", t)
    return " ".join(t.split())


# Canonical profile facts: intent -> (label regex, canonical Q&A question
# whose answer we use). The user answers these ONCE in the Q&A bank.
PROFILE_FACTS: List[Tuple[str, str, str]] = [
    ("name", r"\b(full name|your name|name)\b", "What is your full name?"),
    ("email", r"\be ?mail\b", "What is your email address?"),
    ("phone", r"\b(phone|mobile|whatsapp|contact no|contact number)\b",
     "What is your phone number?"),
    ("location", r"\b(current location|city|address|where do you live)\b",
     "What is your current location?"),
    ("salary", r"\b(expected salary|ctc|compensation|stipend|pay)\b",
     "What is your expected salary?"),
    ("experience", r"\b(total (?:years )?experience|years of experience|experience in years)\b",
     "What is your total experience in years?"),
    ("availability", r"\b(availability|when can you start|start date|notice period)\b",
     "When can you start?"),
    ("qualification", r"\b(highest qualification|degree|education|qualification)\b",
     "What is your highest qualification?"),
]


def resolve_answer(label: str, qa: List[Tuple[str, str]]) -> Optional[Tuple[str, str]]:
    """Maps a field label to (intent, answer) or None.

    `qa` is [(question_key, answer)] from the Q&A bank. Profile-fact
    keywords are checked first (deterministic for name/email/phone…); then
    the user's own questions (exact normalized key, then containment).
    """
    lab = _norm(label)
    if not lab:
        return None

    key_to_answer = dict(qa)

    # 1) Profile facts by keyword.
    for intent, regex, canonical in PROFILE_FACTS:
        if re.search(regex, lab):
            ans = key_to_answer.get(_norm(canonical))
            if ans:
                return intent, ans
            # Label says "name" but the user never answered the canonical
            # question -> fall through; maybe a custom question matches.

    # 2) The user's own Q&A questions: exact key, then paraphrase match.
    if lab in key_to_answer:
        return "custom", key_to_answer[lab]
    lab_toks = set(lab.split())
    candidates = []
    for qk, ans in qa:
        if len(qk) < 12:
            continue
        qk_toks = set(qk.split())
        # Substring either way, or >=80% of the question's words present in
        # the label (handles re-orderings: 'why are you interested' vs
        # 'tell us why you are interested in this role').
        if qk in lab or lab in qk or (
            len(qk_toks) >= 3 and len(qk_toks & lab_toks) / len(qk_toks) >= 0.8
        ):
            candidates.append((qk, ans))
    if candidates:
        # Most specific (longest) question wins.
        candidates.sort(key=lambda c: -len(c[0]))
        return "custom", candidates[0][1]

    return None


@dataclass
class FillResult:
    ok: bool
    reason: str = ""
    steps: int = 0
    filled: List[Dict] = field(default_factory=list)      # [{step, label, intent, answer}]
    unmatched: List[str] = field(default_factory=list)    # labels we chose to leave blank
    submit_found: bool = False
    submit_clicked: bool = False
    screenshots: int = 0

    def to_dict(self) -> dict:
        return {
            "ok": self.ok, "reason": self.reason, "steps": self.steps,
            "filled": len(self.filled), "filled_detail": self.filled,
            "unmatched": self.unmatched,
            "submit_found": self.submit_found, "submit_clicked": self.submit_clicked,
            "screenshots": self.screenshots,
        }


_NEXT_RE = re.compile(r"^(continue|next|proceed|save and continue|submit and continue)$")
_SUBMIT_RE = re.compile(r"^(submit|apply now|apply now and submit|submit application|send application|finish|confirm submission)$")
_SUCCESS_WORDS = ("thank", "success", "application sent", "submitted",
                  "we've received", "we have received", "reference id",
                  "application submitted")
_ERROR_HINTS = ("error", "invalid", "required", "failed", "incorrect")


def classify_button(text: str, is_submit_type: bool) -> Optional[str]:
    """'next' | 'submit' | None for a visible form button."""
    t = _norm(text)
    if not t:
        return None
    if _NEXT_RE.match(t):
        return "next"
    if is_submit_type or _SUBMIT_RE.match(t):
        return "submit"
    return None


# --- browser part (best-effort; live-tuned like B1) ----------------------------

_COLLECT_JS = """() => {
    const norm = (s) => (s || '').toLowerCase().trim();
    const vis = (el) => {
        const r = el.getBoundingClientRect();
        return r.width > 2 && r.height > 2 && el.offsetParent !== null;
    };
    const labelOf = (el) => {
        if (el.id) {
            const l = document.querySelector('label[for="' + el.id + '"]');
            if (l) return norm(l.innerText);
        }
        let p = el;
        for (let i = 0; i < 3 && p; i++) {
            if (p.tagName === 'LABEL') return norm(p.innerText);
            p = p.parentElement;
        }
        const a = el.getAttribute('aria-label');
        if (a) return norm(a);
        const ph = el.getAttribute('placeholder');
        if (ph) return norm(ph);
        // Text sitting just before the field (legend / caption).
        let sib = el.previousElementSibling;
        if (sib && norm(sib.innerText)) return norm(sib.innerText).slice(0, 80);
        return norm(el.name || '').slice(0, 80);
    };
    const fields = [];
    const all = Array.from(document.querySelectorAll('input, textarea, select'));
    all.forEach((el, idx) => {
        const type = (el.type || (el.tagName === 'SELECT' ? 'select' : el.tagName === 'TEXTAREA' ? 'textarea' : 'text')).toLowerCase();
        if (type === 'hidden' || type === 'submit' || type === 'button' || type === 'reset' || type === 'image' || type === 'file') return;
        if (!vis(el)) return;
        if (type === 'radio') {
            // Collect radio options per group name.
            const group = el.name || ('radio-' + idx);
            let entry = fields.find(f => f.tag === 'radio' && f.name === group);
            if (!entry) {
                entry = {tag: 'radio', name: group, label: labelOf(el), options: []};
                fields.push(entry);
            }
            entry.options.push({value: el.value, label: norm(el.nextSibling && el.nextSibling.textContent) || norm(el.value), checked: el.checked, idx: idx});
            return;
        }
        fields.push({
            tag: el.tagName.toLowerCase(), type: type, idx: idx,
            label: labelOf(el).slice(0, 120), value: norm(String(el.value || '')),
            options: el.tagName === 'SELECT'
                ? Array.from(el.options).map(o => norm(o.text))
                : [],
        });
    });
    return fields;
}"""

_APPLY_JS = """(instructions) => {
    const setNative = (el, value) => {
        const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
        const setter = Object.getOwnPropertyDescriptor(proto, 'value').set;
        setter.call(el, value);
        el.dispatchEvent(new Event('input', {bubbles: true}));
        el.dispatchEvent(new Event('change', {bubbles: true}));
    };
    const norm = (s) => (s || '').toLowerCase().trim();
    const all = Array.from(document.querySelectorAll('input, textarea, select'));
    const filled = [];
    for (const ins of instructions) {
        const el = all[ins.idx];
        if (!el) continue;
        try {
            if (ins.kind === 'text') {
                if (norm(el.value) === norm(ins.value)) continue;
                setNative(el, ins.value);
                filled.push(ins.label || ('idx' + ins.idx));
            } else if (ins.kind === 'select') {
                const opts = Array.from(el.options);
                const target = opts.find(o => norm(o.text).includes(norm(ins.value)) || norm(ins.value).includes(norm(o.text)) && norm(o.text).length > 1);
                if (target) { el.value = target.value; el.dispatchEvent(new Event('change', {bubbles: true})); filled.push(ins.label || ('idx' + ins.idx)); }
            } else if (ins.kind === 'radio') {
                const opt = all[ins.idx];
                if (opt && !opt.checked) { opt.click(); filled.push(ins.label || ('idx' + ins.idx)); }
            } else if (ins.kind === 'checkbox') {
                const el2 = all[ins.idx];
                if (el2 && !el2.checked) { el2.click(); filled.push(ins.label || ('idx' + ins.idx)); }
            }
        } catch (e) { /* per-field failures are non-fatal */ }
    }
    return filled;
}"""

_BUTTONS_JS = """() => {
    const norm = (s) => (s || '').toLowerCase().trim();
    const vis = (el) => {
        const r = el.getBoundingClientRect();
        return r.width > 2 && r.height > 2 && el.offsetParent !== null;
    };
    const out = [];
    Array.from(document.querySelectorAll('button, a[href], input[type="submit"], [role="button"]')).forEach((el, idx) => {
        if (!vis(el)) return;
        const t = norm(el.innerText || el.value || el.getAttribute('aria-label') || '').slice(0, 60);
        if (!t) return;
        out.push({idx: idx, text: t, isSubmit: el.type === 'submit'});
    });
    return out;
}"""


async def _click_nth_match(page, buttons_js_list: List[dict], kind: str) -> bool:
    """Clicks the first collected button classified as `kind`. The buttons
    list was collected moments ago from the same DOM, so index-by-
    re-collection keeps this simple and avoids fragile selectors."""
    fresh = await page.evaluate(_BUTTONS_JS)
    for i, b in enumerate(fresh):
        if classify_button(b["text"], b.get("isSubmit", False)) == kind:
            handles = await page.query_selector_all(
                'button, a[href], input[type="submit"], [role="button"]')
            # Only visible ones are in `fresh` — filter identically.
            vis_handles = []
            for h in handles:
                try:
                    if await h.is_visible():
                        vis_handles.append(h)
                except Exception:
                    pass
            if i < len(vis_handles):
                await vis_handles[i].click()
                return True
            return False
    return False


async def run_form_fill(page, *, qa_pairs: List[Tuple[str, str]],
                        resume_file: Optional[str], dry_run: bool,
                        shot_dir: str, max_steps: int = 6) -> FillResult:
    """Fills the application form currently on `page` and walks its steps.

    Never raises — any problem becomes FillResult(ok=False, reason=…).
    """
    res = FillResult(ok=False)
    try:
        os.makedirs(shot_dir, exist_ok=True)
        resume_file = resume_file or None

        for step in range(1, max_steps + 1):
            res.steps = step
            fields = await page.evaluate(_COLLECT_JS)
            res.screenshots += 1

            instructions = []
            for f in fields:
                if f.get("tag") == "file":
                    continue
                ans = resolve_answer(f.get("label", ""), qa_pairs)
                if not ans:
                    if f.get("label") and f.get("tag") != "radio":
                        res.unmatched.append(f["label"][:80])
                    continue
                intent, answer = ans
                if f.get("tag") == "select":
                    instructions.append({"idx": f["idx"], "kind": "select",
                                         "value": answer, "label": f.get("label")})
                elif f.get("tag") == "radio":
                    # Pick the option whose label matches the answer
                    # (numbers/yes-ish words), else the first unchecked.
                    pick = None
                    for o in f.get("options", []):
                        ol = _norm(o.get("label", ""))
                        ov = _norm(str(o.get("value", "")))
                        if ol and (ol == _norm(answer) or _norm(answer) in ol or ov == _norm(answer)):
                            pick = o
                            break
                    if pick is None and f.get("options"):
                        pick = f["options"][0]
                    if pick is not None and not pick.get("checked"):
                        instructions.append({"idx": pick["idx"], "kind": "radio",
                                             "value": answer, "label": f.get("label")})
                else:
                    # text / textarea / email / tel / number / checkbox
                    kind = "checkbox" if f.get("type") == "checkbox" else "text"
                    if kind == "checkbox":
                        low = _norm(answer)
                        if low in ("yes", "true", "y", "1") or low.startswith("yes"):
                            instructions.append({"idx": f["idx"], "kind": "checkbox",
                                                 "value": "1", "label": f.get("label")})
                        else:
                            continue  # don't tick things we didn't answer "yes" to
                    elif not _norm(answer):
                        continue
                    instructions.append({"idx": f["idx"], "kind": kind,
                                         "value": answer, "label": f.get("label")})

            filled_labels = []
            if instructions:
                filled_labels = await page.evaluate(_APPLY_JS, instructions) or []
            for lbl in filled_labels:
                hit = next((i for i in instructions if i.get("label") == lbl), None)
                pair = resolve_answer(hit.get("label", ""), qa_pairs) if hit else None
                res.filled.append({"step": step, "label": lbl[:80],
                                   "intent": (pair[0] if pair else "custom"),
                                   "answer": ((pair[1] if pair else (hit or {}).get("value", "")) or "")[:60]})

            # Resume file upload (exactly one file input).
            if resume_file and os.path.exists(resume_file):
                try:
                    file_inputs = await page.query_selector_all("input[type='file']")
                    for fi in file_inputs:
                        if await fi.is_visible():
                            await fi.set_input_files(resume_file)
                            res.filled.append({"step": step, "label": "resume file",
                                               "intent": "resume", "answer": os.path.basename(resume_file)})
                            break
                except Exception as e:
                    logger.warning(f"[FormFill] resume upload failed: {e}")

            shot = os.path.join(shot_dir, f"form_step_{step}.png")
            try:
                await page.screenshot(path=shot, full_page=True)
            except Exception:
                pass

            buttons = await page.evaluate(_BUTTONS_JS)
            kinds = [classify_button(b["text"], b.get("isSubmit", False)) for b in buttons]

            if "submit" in kinds:
                res.submit_found = True
                if dry_run:
                    res.ok = True
                    res.reason = "dry_run: form filled — stopped before submit"
                    return res
                await _click_nth_match(page, buttons, "submit")
                res.submit_clicked = True
                await page.wait_for_timeout(4000)
                body = _norm((await page.inner_text("body"))[:4000])
                if any(w in body for w in _SUCCESS_WORDS):
                    res.ok = True
                    res.reason = "submitted"
                else:
                    hint = next((w for w in _ERROR_HINTS if w in body), "")
                    res.reason = ("form error after submit — check screenshot"
                                  + (f" (page said '{hint}')" if hint else ""))
                return res

            if "next" in kinds:
                await _click_nth_match(page, buttons, "next")
                try:
                    await page.wait_for_load_state("domcontentloaded", timeout=15000)
                except Exception:
                    pass
                await page.wait_for_timeout(1500)
                continue

            # Neither next nor submit on this step.
            if step == 1 and not fields:
                res.reason = "no form found on page (looked for inputs/selects)"
            elif not fields and not filled_labels:
                res.reason = f"step {step}: no fields and no buttons recognized"
            else:
                res.reason = "form has no recognized Submit button — finish manually"
            return res

        res.reason = f"exceeded {max_steps} steps — finish manually"
        return res
    except Exception as e:
        logger.exception("[FormFill] failed")
        res.ok = False
        res.reason = f"form fill error: {e}"
        return res
