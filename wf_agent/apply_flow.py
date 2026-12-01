"""Per-job application flow (Phase 4).

For each job:
1. open listing, verify vacancy is active
2. read location / experience / compensation / relevance
3. compare against the real profile (screening.run on the detail data)
4. prepare job-specific answers from verified info only
5. fill supported fields
6. STOP before final submission; show details and answers
7. submit only after explicit user approval of that particular application
8. record result; never claim a submission happened without verification

Anything unusual (CAPTCHA, login wall, paid application, external form)
pauses for human help or stops the run.
"""
from __future__ import annotations

import asyncio
import re

from .humanui import ask_human_help, ask_submit_approval
from .screening import Decision, Listing, screen

LOGIN_URL_HINTS = ("login", "signin", "sign_in", "session/new", "signup", "register")
CAPTCHA_HINTS = ("captcha", "recaptcha", "hcaptcha", "are you a human", "verify you are human", "cf-chl", "challenge token")
PAID_HINTS = ("pay to apply", "application fee", "paid application", "payment required")
EXTERNAL_FORM_HINTS = ("typeform.com", "docs.google.com/forms", "forms.gle", "airtable.com", "hackerform", "jotform")
ACTION_BUTTON_RE = re.compile(r"(next|continue|save|submit|complete|finish)", re.I)


class FlowBlocked(Exception):
    """Raised when the job page cannot proceed; the runner records and stops/decides."""


def prepare_answers(listing: Listing, profile: dict) -> dict[str, str]:
    """Deterministic, verified-only answers. No AI, no invented facts."""
    skills = profile.get("verified_skills", [])
    keywords = _role_keywords(listing)
    overlap = [s for s in skills if s.lower() in keywords or s.lower() in listing.title.lower()]
    overlap = overlap[:5] or skills[:3]

    internships = profile.get("experience", [])
    exp_line = "; ".join(
        f"{e['role']} at {e['company']} ({e['period']})" for e in internships[:2]
    )
    projects = profile.get("projects", [])
    edu = profile.get("education", {})

    pitch = (
        f"Hi, I'm {profile.get('name')} - {profile.get('headline')} "
        f"based in {profile.get('city')}, {profile.get('country')}, "
        f"with a {edu.get('degree', 'CS degree')} from {edu.get('institution', 'university')}."
        f" Recent hands-on work: {exp_line}."
        f" Directly relevant skills for this role: {', '.join(overlap)}."
        f" One representative project: {projects[0] if projects else 'see resume'}."
        " I'm available immediately and would welcome the chance to discuss the role."
    )
    return {
        "Pitch / cover note": pitch,
    }


def _role_keywords(listing: Listing) -> str:
    return listing.description_excerpt.lower()


async def build_answers_async(listing: Listing, profile: dict, settings: dict, log) -> tuple[dict[str, str], dict]:
    """Job-specific answers, LLM-generated via NVIDIA NIM when configured.

    Returns (answers, meta). Falls back to the deterministic template when
    the key is missing or the call fails - meta records which path produced
    the message. Never claims LLM generation unless the API was called and
    succeeded, and the output passed validation.
    """
    from . import nim

    meta: dict = {"generator": "template"}
    answers = prepare_answers(listing, profile)
    if str(settings.get("message_generation", "llm")).lower() == "template":
        log("message_generation=template - using verbatim template pitch")
        return answers, meta
    if not nim.is_configured():
        log("no NVIDIA_API_KEY configured - using verbatim template pitch (meta.generator=template)")
        return answers, meta
    try:
        job = {"title": listing.title, "company": listing.company, "description": listing.description_excerpt}
        system, user, _facts = nim.build_pitch_prompt(job, profile)
        key = nim.api_key()
        model = str(settings.get("nim_model", ""))
        if not model:
            models = await asyncio.to_thread(nim.fetch_models, key)
            model = nim.choose_model(models)
        meta["nim_model"] = model
        try:
            text = await asyncio.to_thread(nim.chat, key, model, system, user)
        except nim.NimError as first_err:
            # Reasoning models sometimes spend the whole completion budget on
            # thinking tokens and return empty content; retry with a strong
            # non-reasoning model instead of dropping to the generic template.
            fallback = nim.FALLBACK_MODEL if model != nim.FALLBACK_MODEL else ""
            if not fallback:
                raise
            log(f"LLM pitch failed on {model} ({first_err}); retrying with {fallback}")
            meta["nim_model"] = fallback
            meta["llm_retried_from"] = model
            text = await asyncio.to_thread(nim.chat, key, fallback, system, user)
        issues = nim.validate_pitch(text, profile, job)
        meta["validation_issues"] = list(issues)
        if issues:
            meta["generator"] = "template (llm rejected by validation)"
            meta["rejected_llm_text_head"] = text[:200]
            log(f"LLM pitch rejected for {listing.url}: {'; '.join(issues)} - template used")
            return answers, meta
        answers["Pitch / cover note"] = text
        meta["generator"] = "nvidia-nim"
        return answers, meta
    except Exception as exc:  # noqa: BLE001 - LLm failure never blocks the run
        meta["generator"] = "template (llm error)"
        meta["llm_error"] = f"{type(exc).__name__}: {exc}"
        log(f"LLM pitch failed ({meta['llm_error']}) - template used for {listing.url}")
        return answers, meta


async def open_and_verify(page, listing: Listing, settings: dict, log, dry_run: bool = False):
    """Open the listing page and return (page_text, meta). Raises FlowBlocked."""
    if dry_run:
        text, meta = listing.description_excerpt, {"active": True}
        return text, meta
    try:
        await page.goto(listing.url, wait_until="domcontentloaded", timeout=_ms(settings))
    except Exception as exc:
        raise FlowBlocked(f"listing page failed to load: {type(exc).__name__}: {exc}") from exc
    url_now = page.url
    if any(h in url_now.lower() for h in LOGIN_URL_HINTS):
        verdict = await _resolve_login(page, settings, log)
        if verdict != "resolved":
            raise FlowBlocked("listing requires login and human-help window expired")
    await page.wait_for_timeout(1200)
    text = await page.evaluate("document.body ? document.body.innerText : ''")
    if any(h in (page.url or "").lower() for h in CAPTCHA_HINTS) or (
        any(h in text[:3000].lower() for h in CAPTCHA_HINTS) and await _challenge_widget_present(page)
    ):
        verdict = await _resolve_login(page, settings, log, reason="CAPTCHA/human-verification detected.")
        if verdict != "resolved":
            raise FlowBlocked("human verification not resolved in time")
        text = await page.evaluate("document.body ? document.body.innerText : ''")
    meta = {"active": _vacancy_active(text), "work_type": "remote" if "remote" in (listing.extra.get("work_type", "") or text[:500]) else ""}
    return text, meta


async def _challenge_widget_present(page) -> bool:
    """True only when an actual captcha/challenge widget is in the DOM.

    Body text alone is unreliable: job descriptions legitimately contain
    words like 'captcha-free challenge'... this probe looks at widget markers.
    """
    js = """() => {
      const s = document.documentElement.outerHTML.slice(0, 200000).toLowerCase();
      return /(<iframe[^>]*(recaptcha|hcaptcha|captcha|turnstile)|div[^>]*g-recaptcha|input[^>]*cf-turnstile)/.test(s);
    }"""
    try:
        return bool(await page.evaluate(js))
    except Exception:
        return False


def _vacancy_active(text: str) -> bool:
    low = (text or "")[:4000].lower()
    if re.search(r"(no longer accept|hiring frozen|position.{0,12}filled|application.{0,12}closed)", low):
        return False
    return True


async def _resolve_login(page, settings: dict, log, reason: str = "Wellfound login needed (your session profile will keep it).") -> str:
    log("human help requested")
    return ask_human_help(reason + f" Current URL: {page.url}", int(float(settings.get("human_wait_max_seconds", 300))))


def check_unusual_requirements(text: str, listing: Listing) -> str:
    """Return a blocking reason or '' for paid/unusual/external requirements."""
    low = (text or "").lower()
    for hint in PAID_HINTS:
        if hint in low:
            return f"unusual requirement detected: '{hint}'"
    for hint in EXTERNAL_FORM_HINTS:
        if hint in low:
            return f"external application form detected: '{hint}'"
    return ""


SET_VALUE_JS = """(el, value) => {
  const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
  const setter = Object.getOwnPropertyDescriptor(proto, 'value').set;
  setter.call(el, value);
  el.dispatchEvent(new Event('input', {bubbles: true}));
  el.dispatchEvent(new Event('change', {bubbles: true}));
  return true;
}"""


async def _fill_field(loc, value: str, settings: dict, log, key: str, filled: dict) -> bool:
    """Fill one field. A flaky modal re-render must not kill the whole run.

    Playwright's fill() waits for actionability, which the layered React
    modals defeat (covered/duplicated nodes -> 45s timeouts). Setting the
    value through the native setter plus input/change events updates React
    state the same way typing does, without the actionability wait.
    """
    try:
        await loc.evaluate(SET_VALUE_JS, value, timeout=5000)
        filled[key] = True
        return True
    except Exception:
        pass
    try:
        await loc.fill(value, timeout=8000)
        filled[key] = True
        return True
    except Exception as exc:  # noqa: BLE001 - per-field failure stays per-field
        log(f"field fill failed ({key}): {type(exc).__name__} - continuing without it")
        return False


async def fill_form(page, listing: Listing, profile: dict, answers: dict[str, str], settings: dict, log, dry_run: bool = False) -> dict:
    """Open the application flow, fill supported fields.

    Returns dict with 'fill_report'. Does NOT click the final submit.
    Raises FlowBlocked when the form cannot be reached.
    """
    # In live mode the first "Apply" click usually surfaces the application form
    apply_selectors = [
        'button:has-text("Apply")',
        'a:has-text("Apply")',
        'button[data-test="apply-button"]',
        'button[data-cy="apply-button"]',
    ]
    filled: dict[str, bool] = {}
    if dry_run:
        filled = {"name": True, "email": True, "pitch": True}
        return {"fill_report": filled, "dry_run": True}

    try:
        for sel in apply_selectors:
            btn = page.locator(sel).first
            if await btn.count() > 0 and await btn.is_visible():
                await btn.click(timeout=_ms(settings))
                log(f"clicked initial Apply with '{sel}'")
                break
        else:
            raise FlowBlocked("no Apply button found on listing page")
        # The application modal mounts its fields asynchronously: wait for an
        # actual field before inspecting (2s was too short and made ordinary
        # applications look like unsupported forms).
        try:
            await page.wait_for_selector(
                'div[role="dialog"] textarea, div[role="dialog"] input, '
                'textarea[name*="customQuestionAnswers"], input[type="email"]',
                timeout=12000,
            )
        except Exception:
            pass
        await page.wait_for_timeout(1200)
        dialog_text = await _dialog_text(page)
        # Location gating. The apply modal is authoritative for whether a
        # company accepts India-based applicants.
        #   - Hard block: the modal explicitly says it does not accept
        #     applicants from the user's current location.
        #   - Tightened (unstated-location jobs only): such a job (whose
        #     card did not state a location) goes through ONLY when the modal
        #     positively shows India acceptance ("Hires remotely in India /
        #     Worldwide / Anywhere / Global"). Anything else is skipped.
        low_dialog = (dialog_text or "").lower()
        if "not accepting applications from your current location" in low_dialog:
            raise FlowBlocked("location-restricted: this listing does not accept applicants in India")
        from .screening import location_matches_india as _lmi
        _loc = _lmi(listing)
        _remote_text = _norm(listing.location_text + " " + listing.extra.get("remote_note", ""))
        _is_remote = "remote" in _remote_text
        _unstated = _loc is None and not _is_remote
        if _unstated:
            _accepts = _modal_accepts_india(dialog_text)
            _lines = [" ".join(l.split()) for l in (dialog_text or "").splitlines()]
            _lines = [l for l in _lines if l]
            _region = _region_after(_lines, "hires remotely") or _region_after(_lines, "location")
            log(f"location gate: unstated-location listing | modal region: {_region!r} "
                f"| accepts India: {_accepts} | modal {len(dialog_text or '')} chars: "
                f"{_norm(dialog_text or '')[:120]!r}")
            if not _accepts:
                raise FlowBlocked(
                    "location-restricted: modal does not show India acceptance for an unstated-location listing"
                )
        # Some listings only show their external status inside the modal: the
        # sole action is "Apply on website". Nothing can be submitted here.
        if "managed outside of wellfound" in low_dialog or await _external_apply_modal(page):
            raise FlowBlocked("external-application: this listing is applied to on the company website")
    except FlowBlocked:
        raise
    except Exception as exc:
        raise FlowBlocked(f"apply modal could not be opened: {type(exc).__name__}: {exc}") from exc

    name_sel = page.locator('input[name*="name" i]:not([type="email"]), input[autocomplete="name"]').first
    if await name_sel.count() > 0 and await name_sel.is_visible():
        await _fill_field(name_sel, profile.get("name", ""), settings, log, "name", filled)
    for sel in ('input[type="email"]', 'input[name*="email" i]'):
        loc = page.locator(sel).first
        if await loc.count() > 0 and await loc.is_visible():
            if await _fill_field(loc, profile.get("email", ""), settings, log, "email", filled):
                break
    phone_sel = page.locator('input[type="tel"], input[name*="phone" i], input[autocomplete="tel"]').first
    if await phone_sel.count() > 0 and await phone_sel.is_visible():
        await _fill_field(phone_sel, profile.get("phone", ""), settings, log, "phone", filled)
    textareas = page.locator("textarea:visible")
    count = await textareas.count()
    if count and answers:
        covered = 0
        for i in range(min(count, 2)):
            ta = textareas.nth(i)
            if await ta.count() == 0:
                continue
            label = await _field_label(page, ta)
            pool = list(answers.values())
            value = pool[0]
            if covered == 0 and len(pool) > 1:
                value = pool[1]
            if await _fill_field(ta, value, settings, log, f"textarea_{i}_{label or 'pitch'}", filled):
                covered += 1
    # Wellfound's custom questions can be single-line text inputs, not only
    # textareas. Fill only the ones that map to verified profile facts;
    # anything else is left for a human (submit stays disabled and the job is
    # recorded, never guessed at).
    # Radio/select questions that a verified profile fact settles (the city a
    # required "Which state/city are you based in?" group asks about). Anything
    # else - sponsorship, notice period, consent, experience - is left for a
    # human; nothing here is guessed.
    await _answer_profile_radios(page, profile, log, filled)
    q_inputs = page.locator('div[role="dialog"] input[name*="customQuestionAnswers"]')
    q_count = await q_inputs.count()
    for i in range(min(q_count, 12)):
        el = q_inputs.nth(i)
        try:
            if not await el.is_visible():
                continue
            question = await _question_text(page, el)
            value = _answer_for_question(question, profile, answers)
            if not value:
                continue
            if (await el.input_value() or "").strip():
                continue
            await _fill_field(el, value, settings, log, f"question_{i}", filled)
        except Exception:
            continue

    resume_path = str(profile.get("resume_path", "") or "")
    if resume_path:
        from pathlib import Path as _P

        if _P(resume_path).exists():
            file_input = page.locator('input[type="file"]').first
            if await file_input.count() > 0:
                try:
                    await file_input.set_input_files(resume_path, timeout=_ms(settings))
                    filled["resume"] = True
                except Exception as exc:
                    log(f"resume upload failed: {type(exc).__name__}")

    unanswered = await _required_unanswered(page)
    if unanswered:
        raise FlowBlocked(
            "required questions the profile cannot truthfully answer: " + " | ".join(unanswered[:5])
        )
    blank_questions = await _blank_custom_questions(page)
    if blank_questions:
        raise FlowBlocked(
            "required questions the profile cannot truthfully answer: "
            + " | ".join(blank_questions[:5])
        )
    return {"fill_report": filled, "dry_run": False}


def _answer_for_question(question: str, profile: dict, answers: dict[str, str]) -> str:
    """Verified-fact mapping for Wellfound custom questions.

    Only facts that exist in the profile are returned; every other question
    returns "" so the job is recorded for a human instead of invented.
    """
    q = (question or "").lower()
    if not q:
        return ""
    pitch = (answers or {}).get("Pitch / cover note", "")
    if "github" in q or "git hub" in q:
        return str(profile.get("github") or "")
    if "linkedin" in q:
        return str(profile.get("linkedin") or "")
    if "portfolio" in q or "website" in q or "personal site" in q:
        return str(profile.get("github") or "")
    if "phone" in q or "contact number" in q:
        return str(profile.get("phone") or "")
    if any(k in q for k in ("city", "location", "where are you based", "current location", "country")):
        return f"{profile.get('city', '')}, {profile.get('country', '')}".strip(", ")
    if any(k in q for k in ("why", "interest", "about you", "about yourself", "tell us",
                            "describe", "achievement", "proud", "introduce", "strength",
                            "cover letter", "anything else", "note to")):
        return pitch if len(pitch) <= 900 else pitch[:900]
    return ""


async def _question_text(page, locator) -> str:
    js = """(el) => {
      const parts = [];
      const lbl = el.closest('label');
      if (lbl) parts.push(lbl.innerText || '');
      const byFor = el.id ? document.querySelector(`label[for="${el.id}"]`) : null;
      if (byFor) parts.push(byFor.innerText || '');
      let n = el.parentElement;
      for (let i = 0; i < 4 && n; i++, n = n.parentElement) {
        const t = (n.innerText || '').trim();
        if (t) { parts.push(t.slice(0, 400)); break; }
      }
      return parts.join(' ').slice(0, 500);
    }"""
    try:
        return str(await locator.evaluate(js) or "")
    except Exception:
        return ""


async def _blank_custom_questions(page) -> list[str]:
    """Custom-question controls still empty, with their question text."""
    js = """() => {
      const out = [];
      document.querySelectorAll('input[name*="customQuestionAnswers"], textarea[name*="customQuestionAnswers"]')
        .forEach(el => {
          const r = el.getBoundingClientRect();
          if (!(r.width || r.height)) return;
          if (String(el.value || '').trim() !== '') return;
          let n = el.parentElement, q = '';
          for (let i = 0; i < 4 && n; i++, n = n.parentElement) {
            const t = (n.innerText || '').trim();
            if (t) { q = t.slice(0, 160); break; }
          }
          out.push(q || el.name || 'custom question');
        });
      return out.slice(0, 6);
    }"""
    try:
        return list(await page.evaluate(js) or [])
    except Exception:
        return []


async def _answer_profile_radios(page, profile: dict, log, filled: dict) -> None:
    """Select radio options that the verified profile settles (city/state only)."""
    city = str(profile.get("city") or "").strip().lower()
    if not city:
        return
    groups = await _radio_groups(page)
    for group in groups:
        question = (group.get("question") or "").lower()
        if not any(k in question for k in ("city", "state", "based in", "current location", "where are you")):
            continue
        for option in group.get("options") or []:
            text = (option.get("text") or "").lower()
            if not text or "none of the above" in text:
                continue
            match = city in text or ("bengaluru" in text and city.startswith("bangal"))
            if not match:
                continue
            if await _click_radio(page, group.get("name", ""), option.get("text", "")):
                filled[f"radio_{(group.get('name') or 'question')[:24]}"] = True
                log(f"selected radio option {option.get('text')!r} for question "
                    f"{(group.get('question') or '')[:60]!r} (profile city)")
            break


async def _radio_groups(page) -> list[dict]:
    """Radio groups in the apply modal, with the question and each option label.

    Wellfound wraps the whole question block in one label, so a naive
    closest('label') returns identical text for every option. Option text is
    therefore taken from the nearest small ancestor, and the question is the
    group's text with those option labels removed.
    """
    js = """() => {
      const vis = (el) => { const r = el.getBoundingClientRect();
        return !!(r.width || r.height) && getComputedStyle(el).visibility !== 'hidden'; };
      const dlgs = [...document.querySelectorAll('div[role="dialog"], [role="dialog"]')].filter(vis);
      const root = dlgs[dlgs.length - 1];
      if (!root) return [];
      const optionText = (el) => {
        let n = el.parentElement;
        for (let i = 0; i < 4 && n; i++, n = n.parentElement) {
          const t = (n.innerText || '').replace(/\\s+/g, ' ').trim();
          if (t && t.length <= 60) return t;
        }
        return (el.value || '').trim();
      };
      const groups = {};
      root.querySelectorAll('input[type="radio"]').forEach(el => {
        const name = el.name || '';
        if (!name) return;
        const text = optionText(el);
        if (!groups[name]) groups[name] = {name, question: '', options: [], el};
        if (text && !groups[name].options.some(o => o.text === text)) {
          groups[name].options.push({text, value: el.value || ''});
        }
      });
      Object.values(groups).forEach(g => {
        // The options block: nearest ancestor that contains every option label.
        let block = g.el.parentElement;
        for (let i = 0; i < 6 && block; i++, block = block.parentElement) {
          const t = (block.innerText || '').replace(/\\s+/g, ' ');
          if (g.options.every(o => t.includes(o.text))) break;
        }
        // The question is the block immediately above the options.
        let q = '', node = block;
        for (let i = 0; i < 4 && node; i++, node = node.parentElement) {
          const prev = node.previousElementSibling;
          const t = prev ? (prev.innerText || '').replace(/\\s+/g, ' ').trim() : '';
          if (t && t.length > 3 && !g.options.some(o => t.includes(o.text))) { q = t; break; }
        }
        if (!q && block) {
          let t = (block.innerText || '');
          g.options.forEach(o => { t = t.split(o.text).join(' '); });
          q = t.replace(/\\s+/g, ' ').trim();
        }
        g.question = q.slice(0, 300);
        delete g.el;
      });
      return Object.values(groups);
    }"""
    try:
        return list(await page.evaluate(js) or [])
    except Exception:
        return []


async def _click_radio(page, name: str, option_text: str) -> bool:
    """Click a radio option by its option label (real click so React updates)."""
    js = """([name, want]) => {
      const vis = (el) => { const r = el.getBoundingClientRect(); return !!(r.width || r.height); };
      const dlgs = [...document.querySelectorAll('div[role="dialog"], [role="dialog"]')].filter(vis);
      const root = dlgs[dlgs.length - 1];
      if (!root) return false;
      const optionText = (el) => {
        let n = el.parentElement;
        for (let i = 0; i < 4 && n; i++, n = n.parentElement) {
          const t = (n.innerText || '').replace(/\\s+/g, ' ').trim();
          if (t && t.length <= 60) return t;
        }
        return (el.value || '').trim();
      };
      const radios = [...root.querySelectorAll('input[type="radio"]')]
        .filter(el => (el.name || '') === name);
      for (const el of radios) {
        if (optionText(el) === want) {
          el.click();
          return true;
        }
      }
      return false;
    }"""
    try:
        return bool(await page.evaluate(js, [name, option_text]))
    except Exception:
        return False


async def _dialog_text(page) -> str:
    """Text of the last VISIBLE dialog.

    Wellfound keeps closed modals mounted with role="dialog", so picking the
    last node in the DOM can return a hidden (empty) dialog while the real
    apply modal is open - which made the location gate reject genuine matches.
    """
    js = """() => {
      const vis = (el) => { const r = el.getBoundingClientRect();
        return !!(r.width || r.height) && getComputedStyle(el).visibility !== 'hidden'; };
      const dlgs = [...document.querySelectorAll('div[role="dialog"], [role="dialog"]')].filter(vis);
      const d = dlgs[dlgs.length - 1];
      return d ? (d.innerText || '') : '';
    }"""
    try:
        return str(await page.evaluate(js) or "")
    except Exception:
        return ""


_MODAL_LABELS = (
    "job type", "visa sponsorship", "relocation", "remote work policy",
    "company location", "location", "salary", "posted", "apply to",
)


def _region_after(lines: list[str], phrase: str) -> str:
    """The value of a modal label, keeping it on its own line.

    The apply modal stacks label/value pairs one per line; the raw line breaks
    are what separate "Hires remotely in / Tampa, Florida" from the next label
    ("Remote work policy"). Collapsing them first made a US city look remote.

    Only whole-label matches count: a substring search made "Relocation Not
    Allowed" answer a "Location" lookup, and "Hires remotely everywhere" (no
    "in") miss the remote-scope check entirely.
    """
    for i, line in enumerate(lines):
        low = line.lower().strip()
        if not (low == phrase or low.startswith(phrase + " ") or low.startswith(phrase + ":")):
            continue
        value = low[len(phrase):].strip(" :\t")
        if value.startswith("in "):
            value = value[3:].strip(" :\t")
        if value in ("", "in"):
            nxt = i + 1
            # the value sometimes sits on the line after a bare "in"
            if value == "" and nxt < len(lines) and lines[nxt].strip().lower() == "in":
                nxt += 1
            if nxt < len(lines):
                value = lines[nxt].lower()
        for label in _MODAL_LABELS:
            pos = value.find(label)
            if pos > 0:
                value = value[:pos]
        return value.strip(" :,\t")
    return ""


def _modal_accepts_india(dialog_text: str) -> bool:
    """True only when the apply modal positively shows India acceptance.

    The modal carries a job summary with "Hires remotely in <region>" (and
    sometimes a "Location" line). An unstated-location listing is allowed
    through only when that region is India-compatible: India itself, or a
    genuinely global scope (Worldwide/Anywhere/Everywhere/Global), or the
    region is simply "Remote". A specific city/country - "Tampa, Florida" -
    or no region info at all is not accepted.
    """
    lines = [" ".join(line.split()) for line in (dialog_text or "").splitlines()]
    lines = [line for line in lines if line]
    if "not accepting applications from your current location" in " ".join(lines).lower():
        return False
    region = _region_after(lines, "hires remotely")
    if not region:
        region = _region_after(lines, "location")
    if not region:
        return False
    if "india" in region:
        return True
    if any(k in region for k in ("worldwide", "anywhere", "everywhere", "global")):
        return True
    return region.strip() == "remote"


async def _external_apply_modal(page) -> bool:
    """True when the open apply modal only offers an off-site application."""
    js = """() => {
      const vis = (el) => { const r = el.getBoundingClientRect();
        return !!(r.width || r.height) && getComputedStyle(el).visibility !== 'hidden'; };
      const dlgs = [...document.querySelectorAll('div[role="dialog"], [role="dialog"]')].filter(vis);
      const root = dlgs[dlgs.length - 1];
      if (!root) return false;
      const btns = [...root.querySelectorAll('a, button, [role=button]')].filter(vis)
        .map(b => (b.innerText || b.getAttribute('aria-label') || '').trim().toLowerCase());
      return btns.some(t => /apply (?:on|at) (?:the )?(?:company|website|their)/.test(t));
    }"""
    try:
        return bool(await page.evaluate(js))
    except Exception:
        return False


async def _submit_button_state(page) -> dict:
    """Whether the application dialog's submit control exists and is disabled,
    plus the visible required controls still empty (their question text).

    Wellfound disables submit until every required control is answered; a
    disabled submit makes Playwright's click wait out its full timeout and
    previously surfaced as a misleading "no submit button was reachable".
    """
    js = """() => {
      const vis = (el) => { const r = el.getBoundingClientRect();
        return !!(r.width || r.height) && getComputedStyle(el).visibility !== 'hidden'; };
      const dlgs = [...document.querySelectorAll('div[role="dialog"], [role="dialog"]')].filter(vis);
      const root = dlgs[dlgs.length - 1];
      if (!root) return {found: false};
      const subs = [...root.querySelectorAll('button[type="submit"], input[type="submit"]')].filter(vis);
      const label = (el) => {
        let n = el.parentElement;
        for (let i = 0; i < 4 && n; i++, n = n.parentElement) {
          const t = (n.innerText || '').trim();
          if (t) return t.slice(0, 140);
        }
        return el.getAttribute('aria-label') || el.name || 'required field';
      };
      const empty = [];
      root.querySelectorAll('input, textarea, select').forEach(el => {
        if (!vis(el) || el.disabled) return;
        const t = (el.type || '').toLowerCase();
        if (['hidden','submit','button','file'].includes(t)) return;
        if (t === 'radio' || t === 'checkbox') {
          const group = root.querySelectorAll(`input[type="${t}"][name="${el.name}"]`);
          if (group.length && [...group].some(g => g.checked)) return;
          if (!!el.required) empty.push(label(el));
          return;
        }
        if (!!el.required && String(el.value || '').trim() === '') empty.push(label(el));
      });
      return {found: subs.length > 0, disabled: subs.length > 0 && subs.some(b => b.disabled),
              empty_required: [...new Set(empty)].slice(0, 8)};
    }"""
    try:
        return dict(await page.evaluate(js) or {})
    except Exception:
        return {"found": False}


async def _field_label(page, locator) -> str:
    try:
        return (await locator.get_attribute("aria-label")) or (await locator.get_attribute("name")) or ""
    except Exception:
        return ""


async def _required_unanswered(page) -> list[str]:
    """List _visible_ required controls that are still empty, with their question text.

    Only genuinely unanswered REQUIRED fields are reported; optional fields
    are left blank by design.
    """
    js = """() => {
      const out = [];
      const els = document.querySelectorAll('input[required], textarea[required], select[required]');
      for (const el of els) {
        const style = window.getComputedStyle(el);
        if (style.display === 'none' || style.visibility === 'hidden') continue;
        const rect = el.getBoundingClientRect();
        if (rect.width === 0 && rect.height === 0) continue;
        const type = (el.type || el.getAttribute('type') || '').toLowerCase();
        if (['radio','checkbox','file','hidden','submit','button'].includes(type)) continue;
        const filled = ['checkbox','radio'].includes(type) ? false : (String(el.value || '').trim() !== '');
        // radio/checkbox singletons rarely carry the question; skip them here
        if (['radio','checkbox'].includes(type)) continue;
        if (!filled) {
          const lbl = el.closest('label')?.innerText || '';
          const aria = el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.name || '';
          const q = el.closest('div')?.innerText?.slice(0, 160) || '';
          out.push((lbl || aria || q).trim());
        }
      }
      return out.filter(Boolean).slice(0, 10);
    }"""
    try:
        return list(await page.evaluate(js) or [])
    except Exception:
        return []


async def confirm_and_submit(page, listing: Listing, dry_run: bool, want_submit: bool, settings: dict, log, answers: dict[str, str] | None = None) -> dict:
    """Submission step; only after explicit per-application approval.

    After the primary submit click, the application flow may continue through
    further modal steps (e.g. an interview screen that completes only when
    its Save button is clicked). Those steps are inside the already-approved
    application and are completed here until no step remains.
    """
    if dry_run:
        return {"submitted": want_submit, "verified": False, "note": "dry-run - nothing submitted"}
    if not want_submit:
        return {"submitted": False, "verified": False, "note": "user chose to skip; no submission attempt"}
    state = await _submit_button_state(page)
    if state.get("found") and state.get("disabled"):
        blockers = state.get("empty_required") or []
        note = "submit button is disabled by required questions the profile cannot truthfully answer"
        if blockers:
            note += ": " + " | ".join(blockers[:6])
        return {"submitted": False, "verified": False, "note": note,
                "diagnostics": {"disabled_submit": True, "empty_required": blockers}}
    submit_selectors = [
        'button[data-testid="submit-application-button"]',
        'button[data-test="submit-application"]',
        'button[data-cy="submit-application"]',
        'button:has-text("Submit application")',
        'button:has-text("Submit Application")',
        'button[type="submit"]:has-text("Submit")',
        'button:has-text("Submit")',
        'div[role="dialog"] button[type="submit"]',
        'div[role="dialog"] button:has-text("Submit")',
    ]
    attempts = {
        "selected": None,
        "error": "",
        "diagnostics": {},
    }
    for sel in submit_selectors:
        btn = page.locator(sel).last
        try:
            if await btn.count() > 0 and await btn.is_visible():
                await btn.click(timeout=_ms(settings))
                log(f"submitted with '{sel}' after explicit approval")
                await page.wait_for_timeout(5000)
                steps = await _complete_later_steps(page, dict(answers or {}), settings, log)
                # Capture the post-click state BEFORE verification navigates away:
                # this is the only honest evidence of whether the form accepted the
                # submit (modal still open with an error, confirmation, or nothing).
                after = await _form_diagnostics(page)
                dlg_text = _norm(await _dialog_text(page))
                after["dialog_open"] = bool(dlg_text)
                after["dialog_text"] = dlg_text[-700:]
                shot = await _capture_unverified(page, listing.url)
                if shot:
                    after["screenshot"] = shot
                log(f"post-submit {listing.url} | dialog open: {bool(dlg_text)} | "
                    f"modal tail: {dlg_text[-160:]!r} | screenshot: {shot or 'none'}")
                verified = await _verify_success(page, title=listing.title, company=listing.company, settings=settings)
                if verified:
                    return {"submitted": True, "verified": True, "note": "",
                            "later_steps": steps, "diagnostics": after}
                note = "submit clicked; Applied-page confirmation not found"
                if steps.get("blocked_reason"):
                    note += "; " + steps["blocked_reason"]
                if dlg_text:
                    note += f" | application form still open after submit: {dlg_text[-160:]}"
                return {"submitted": True, "verified": False, "note": note,
                        "later_steps": steps, "diagnostics": after}
        except Exception as exc:
            attempts["error"] = f"{type(exc).__name__}: {exc}"
            attempts["selected"] = sel
            break
    # No reachable submit control: capture the live modal state so the report
    # explains what actually blocked it (missing required fields, wizard step,
    # different control semantics...).
    attempts["diagnostics"] = await _form_diagnostics(page)
    note = "explicitly approved, but no submit button was reachable"
    if attempts["error"]:
        note += f" (last selector {attempts['selected']!r} -> {attempts['error']})"
    else:
        buttons = attempts["diagnostics"].get("buttons") if isinstance(attempts["diagnostics"], dict) else None
        if buttons:
            note += f" | visible buttons: {buttons[:8]}"
    return {"submitted": False, "verified": False, "note": note, "diagnostics": attempts["diagnostics"]}


async def _dialog_action_buttons(page) -> tuple[list[dict], str]:
    """Clickable Next/Continue/Save/Submit-style buttons inside an open
    application dialog, plus whether a required empty input blocks progress.
    Returns (buttons, blocking_reason)."""
    js = """() => {
      const dlg = document.querySelector('div[role="dialog"], [role="dialog"]');
      if (!dlg) return {open: false};
      const visible = (el) => { const r = el.getBoundingClientRect();
        return !!(r.width || r.height) && getComputedStyle(el).visibility !== 'hidden'; };
      const buttons = [];
      dlg.querySelectorAll('button, [role=button], input[type=submit]').forEach(b => {
        if (!visible(b) || b.disabled) return;
        const text = (b.innerText || b.getAttribute('aria-label') || b.value || '').trim();
        buttons.push({text: text.slice(0, 40), type: (b.getAttribute('type') || '').toLowerCase(),
                      testid: b.getAttribute('data-testid') || ''});
      });
      const emptyRequired = [];
      dlg.querySelectorAll('input[required], textarea[required], select[required]').forEach(el => {
        if (!visible(el)) return;
        const t = (el.type || '').toLowerCase();
        if (['radio','checkbox','file','hidden','submit','button'].includes(t)) return;
        if (String(el.value || '').trim() === '') {
          const q = el.closest('div')?.innerText?.slice(0, 120) || el.getAttribute('aria-label') || el.name || '';
          emptyRequired.push(q.trim());
        }
      });
      return {open: true, buttons, emptyRequired: emptyRequired.slice(0, 6)};
    }"""
    try:
        data = await page.evaluate(js) or {}
        if not data.get("open"):
            return [], ""
        buttons = [b for b in (data.get("buttons") or [])
                   if b.get("type") in ("submit", "", "button")
                   and ACTION_BUTTON_RE.search(b.get("text", ""))]
        # order submit/continue last-step buttons FIRST, then next/save steps;
        # clicking the strongest action first is harmless inside an approved flow
        buttons.sort(key=lambda b: 0 if re.search(r"(submit application|complete|finish)", b["text"], re.I) else 1)
        blockers = data.get("emptyRequired") or []
        return buttons, ("interview/follow-up step has required empty fields: " + " | ".join(blockers)) if blockers else ""
    except Exception as exc:
        return [], f"dialog diagnostics failed: {type(exc).__name__}: {exc}"


async def _complete_later_steps(page, answers: dict, settings: dict, log, max_steps: int = 5) -> dict:
    """Click through remaining modal steps (interview screen's Save button,
    Continue-on-next pages) of an APPROVED application flow.

    Empty required questions stop the step-through (they need truthful human
    answers); plain textareas are filled with the approved pitch text.
    """
    clicked: list[str] = []
    for round_no in range(max_steps):
        # fill any newly visible textareas with the approved pitch text
        pool = list(answers.values())
        try:
            dlg = page.locator('div[role="dialog"], [role="dialog"]').first
            if await dlg.count() > 0:
                tas = dlg.locator("textarea:visible")
                for i in range(await tas.count()):
                    ta = tas.nth(i)
                    if (await ta.input_value() or "").strip() == "" and pool:
                        await ta.fill(pool[min(i, len(pool) - 1)], timeout=_ms(settings))
        except Exception:
            pass
        buttons, blocker = await _dialog_action_buttons(page)
        if not buttons:
            return {"clicked": clicked, "blocked_reason": blocker}
        target = buttons[0]
        if blocker:
            log(f"flow step-through stopped: {blocker}")
            return {"clicked": clicked, "blocked_reason": blocker}
        try:
            dlg = page.locator('div[role="dialog"], [role="dialog"]').first
            text = target["text"]
            loc = dlg.locator(f'button:has-text("{text.split(chr(34))[0][:40]}")').first
            await loc.click(timeout=_ms(settings))
            clicked.append(text)
            log(f"application flow: clicked '{text}' (continuing approved submission)")
            await page.wait_for_timeout(4500)
            text_now = await _safe_text(page)
            if any(s in text_now.lower() for s in ("application sent", "application submitted", "we've received your application", "successfully applied")):
                return {"clicked": clicked, "blocked_reason": ""}
        except Exception as exc:
            return {"clicked": clicked, "blocked_reason": f"step click failed: {type(exc).__name__}: {exc}"}
    return {"clicked": clicked, "blocked_reason": f"{max_steps} extra flow steps clicked without final confirmation - stopped for safety"}


async def _safe_text(page) -> str:
    try:
        return await page.evaluate("document.body ? document.body.innerText : ''") or ""
    except Exception:
        return ""


async def _form_diagnostics(page) -> dict:
    """Snapshot the application modal: visible buttons, empty required inputs, text."""
    js = """() => {
      const buttons = [];
      document.querySelectorAll('button, [role=button], input[type=submit]').forEach(b => {
        const r = b.getBoundingClientRect();
        if (r.width || r.height) {
          buttons.push({text: (b.innerText || b.getAttribute('aria-label') || b.value || '').slice(0, 50),
                        cls: String(b.className || '').slice(0, 60),
                        disabled: !!b.disabled,
                        testid: b.getAttribute('data-testid') || b.getAttribute('data-test') || b.getAttribute('data-cy') || ''});
        }
      });
      const inputs = [];
      document.querySelectorAll('input, textarea, select').forEach(e => {
        const r = e.getBoundingClientRect();
        if (r.width || r.height) {
          inputs.push({type: e.type || e.tagName, required: !!e.required, empty: String(e.value || '').length === 0,
                       name: (e.name || e.getAttribute('aria-label') || e.placeholder || '').slice(0, 50)});
        }
      });
      return {buttons: buttons.slice(0, 25), inputs: inputs.slice(0, 30),
              text: ((document.body && document.body.innerText) || '').slice(0, 1200)};
    }"""
    try:
        return await page.evaluate(js)
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}


def _norm(s: str) -> str:
    """Collapse whitespace + lowercase, so Applied-page text matches reliably."""
    return " ".join((s or "").lower().split())


async def _capture_unverified(page, url: str) -> str:
    """Screenshot of the page after an unverified submit click (evidence only)."""
    try:
        from pathlib import Path as _P

        name = url.rstrip("/").rsplit("/", 1)[-1][:60] or "job"
        out_dir = _P("state") / "submit_shots"
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"{name}.png"
        await page.screenshot(path=str(path), full_page=False)
        return str(path)
    except Exception:
        return ""


async def _verify_success(page, title: str = "", company: str = "", settings: dict | None = None) -> bool:
    """Submission evidence: page confirmation text, else the account's Applied page.

    The Applied page is authoritative: it lists title+company with a fresh
    timestamp only after a real submission.

    Robustness rules:
    - compare normalized text (whitespace/case) instead of raw innerText;
    - match the title on its own when the card has no company name (cards
      scraped without a company used to fail verification forever);
    - retry the Applied page load once with a longer settle wait - the page
      renders application rows asynchronously.
    """
    text = ""
    try:
        text = await page.evaluate("document.body ? document.body.innerText : ''")
    except Exception:
        text = ""
    low = _norm(text)
    if any(s in low for s in ("application sent", "application submitted", "we've received your application", "successfully applied")):
        return True
    t = _norm(title).split("(")[0].strip()
    c_head = _norm(company).split("(")[0].strip()
    c_first = c_head.split()[0] if c_head else ""
    # fall back to the account's Applied page (ordinary read-only navigation)
    for wait_s in (5, 10):
        try:
            await page.goto("https://wellfound.com/jobs/applications", wait_until="domcontentloaded", timeout=_ms(settings or {}))
            await page.wait_for_timeout(wait_s * 1000)
            text = await page.evaluate("document.body ? document.body.innerText : ''")
        except Exception:
            continue
        low = _norm(text)
        title_ok = bool(t) and t[:24] in low
        # cards without a company keep the verdict title-only
        company_ok = (not c_first) or (c_first in low) or (c_head and c_head[:20] in low)
        return bool(title_ok and company_ok)
    return False


def _ms(settings: dict) -> int:
    return int(float(settings.get("page_timeout_seconds", 45)) * 1000)
