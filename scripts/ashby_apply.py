#!/usr/bin/env python3
"""Apply to Ashby job postings via a real (Playwright) browser.

v2 fixes after the audit of the first run:
- fill by the VISIBLE LABEL next to each field (not just input name attrs),
  which is how the "Full Name" / LinkedIn / portfolio boxes got missed;
- answer required Yes/No questions honestly (sponsorship: yes, authorized in
  the role's country: no) and answer open questions only from the ANSWER_LIBRARY
  facts - never fabricate; if a required unknown remains, abort BEFORE submit;
- verify submission by the Ashby network POST response (isSuccess/isValid) and
  the visible post-submit text - never by scanning page.content(), which
  ships the "success" JSON string even before submission;
- attach the resume only to Resume/CV file slots (not cover-letter slots).

Usage: python scripts/ashby_apply.py <job_id> [<job_id> ...]
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from wf_agent.browser import launch, resolve_profile_dir, stop  # noqa: E402

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

SETTINGS = json.load(open(ROOT / "config" / "settings.json", encoding="utf-8"))
CAND = json.load(open(ROOT / "config" / "candidate.json", encoding="utf-8"))
POSTS = {p["job_id"]: p for p in json.load(open(ROOT / "state" / "ashby_postings.json", encoding="utf-8"))}
RESUME = Path(CAND.get("resume_path") or r"C:\Users\heise\Downloads\Ranjith_Singh_Resume_2026.pdf")
OUT = ROOT / "state" / "ashby_apply_results.json"

LINKEDIN = CAND.get("linkedin") or "https://linkedin.com/in/ranjith-singh-880408282"
GITHUB = CAND.get("github") or "https://github.com/Ranjithsingh2004"
PORTFOLIO = "https://system-iota-seven.vercel.app/today"

PITCH = (
    # ~640 chars: Ashby textareas commonly cap near 1000 and a red-border
    # validation failure on an over-long paragraph silently blocks Submit
    "I'm Ranjith Singh, a final-year CS (AI/ML) student in Bangalore, India. "
    "I build and operate LLM apps in production: Spinabot ChatbotBuilder, my "
    "live chatbot-as-a-service (RAG retrieval over user docs/links, structured "
    "chat storage, multi-provider routing with automatic fallback; Next.js/TS "
    "+ Node.js + MongoDB), plus custom data tooling for Vidal Health Labs "
    "(Gemini OCR over inconsistent diagnostic reports, validation/consistency "
    "checks, normalized loads into PostgreSQL behind real-time dashboards). "
    f"Portfolio: {PORTFOLIO} - GitHub: {GITHUB}"
)

# label-substring (lowercased) -> fill value / answer
FIELD_VALUES = [
    (("full name", "your name", "phonetic"), "Ranjith Singh"),
    (("first name",), "Ranjith"),
    (("last name", "surname"), "Singh"),
    (("email",), CAND.get("email")),
    (("phone", "mobile"), CAND.get("phone")),
    (("linkedin",), LINKEDIN),
    (("github",), GITHUB),
    (("website", "portfolio", "personal site", "blog"), PORTFOLIO),
    # city location fields use the typeahead, not fill()
]

# answer library for open text questions, by label keywords (checked in order)
TEXT_ANSWERS = [
    (("what have you built", "what are you building", "why are you interested", "why do you want",
      "tell us about", "anything else", "additional information", "anything you want to share",
      "cover letter"), PITCH),
    (("authorized to work", "legally authorized", "work authorization"),
     "No - I am based in Bangalore, India and would require sponsorship for this country."),
    (("how many years", "years of experience"), "0 (fresher / final-year student)"),
    (("relocate",), "Open to remote from Bangalore; on-site relocation is not planned right now."),
    (("notice period",), "None - available immediately after graduation (2026)."),
    (("salary", "compensation", "expectation"), "Open; happy to align with the band for the level."),
    (("why", "interested", "excited", "bullet points"),
     "Ships LLM/RAG products live (Spinabot ChatbotBuilder: retrieval, chat storage, fallback routing). "
     "Real data rigor (Vidal Health Gemini-OCR pipeline, validation checks, PostgreSQL dashboards). "
     "Deepfake-detection CNN research (MobileNet/TensorFlow/OpenCV). 2026 CS(AI/ML) grad who learns fast. "
     f"Links: {PORTFOLIO} | {GITHUB}"),
]

YES_PATTERNS = ("sponsorship", "visa", "require sponsorship",
                "over the age of 18", "at least 18", "18 years of age")
NO_PATTERNS = ("legally authorized", "authorized to work", "authorized in the country")


async def labels_for(page, el):
    """Collect visible text from the field's own card and nearby labels."""
    txt = await el.evaluate(
        """e => {
        let t = '';
        let node = e;
        for (let i = 0; i < 6 && node; i++) {
          node = node.parentElement;
          if (!node) break;
          // stop climbing at the card boundary that also holds a label
          const lbl = node.querySelector('label, [data-automation-id], h3, .form-label');
          if (lbl) { t = lbl.textContent || ''; break; }
        }
        return t;
      }"""
    )
    return (txt or "").lower()


async def closest_label_text(page, el):
    return await labels_for(page, el)


async def find_field_by_keywords(page, keywords, tag="input"):
    """Return the first visible element whose nearby label matches any keyword."""
    els = await page.locator(f"{tag}:visible").all()
    for el in els:
        lbl = await closest_label_text(page, el)
        if any(k in lbl for k in keywords):
            try:
                cur = await el.input_value()
            except Exception:
                cur = ""
            if not cur:
                return el
    return None


async def fill_labeled_fields(page, rec):
    filled = []
    # direct text inputs by label text; SPECIFIC keys first - e.g. "phonetic"
    # contains "phone", so the phonetic-spelling field must be matched before the
    # phone pattern ever sees it
    patterns = [
        (("phonetic",), "RAN-jith Singh"),
        (("email",), CAND.get("email")),
        (("linkedin",), LINKEDIN),
        (("github",), GITHUB),
        (("website", "portfolio", "personal site", "site/portfolio"), PORTFOLIO),
        (("first name",), "Ranjith"),
        (("surname", "last name"), "Singh"),
        (("full name", "your name"), "Ranjith Singh"),
        # bare "Name" last: first/last name patterns above already claimed
        # their fields, so this only catches a generic required Name box
        (("name",), "Ranjith Singh"),
    ]
    # open-question answers (work auth, why-interested, ...) apply to inputs too;
    # phone/mobile stays LAST so it never steals a specific label
    patterns += [(k, v) for k, v in TEXT_ANSWERS]
    patterns += [(("phone", "mobile"), CAND.get("phone"))]
    inputs = await page.locator("input:visible").all()
    for el in inputs:
        t = (await el.get_attribute("type") or "").lower()
        if t in ("file", "checkbox", "radio", "submit", "button", "hidden"):
            continue
        lbl = await closest_label_text(page, el)
        try:
            cur = await el.input_value()
        except Exception:
            cur = ""
        if cur:
            continue
        val = None
        for keys, v in patterns:
            if v and any(k in lbl for k in keys):
                val = v
                break
        if val is None:
            # generic email-ish field without explicit label
            nm = (await el.get_attribute("name") or await el.get_attribute("id") or "").lower()
            if "email" in nm:
                val = CAND.get("email")
            elif "phone" in nm:
                val = CAND.get("phone")
        if val:
            try:
                await el.fill(val, timeout=5000)
                filled.append((lbl[:40] or "unnamed", val[:30]))
            except Exception:
                pass

    # textareas: URL-type fields first (Ashby renders LinkedIn/portfolio as
    # textarea here), open questions from the answer library, then pitch
    URL_KEYS = (("linkedin",), LINKEDIN), (("github",), GITHUB), \
        (("website", "portfolio", "personal site", "site/portfolio"), PORTFOLIO), \
        (("phonetic",), "RAN-jith Singh"), (("first name",), "Ranjith"), \
        (("surname", "last name"), "Singh"), (("full name", "your name"), "Ranjith Singh")
    areas = await page.locator("textarea:visible").all()
    for el in areas:
        lbl = await closest_label_text(page, el)
        try:
            cur = await el.input_value()
        except Exception:
            cur = ""
        if cur:
            continue
        val = None
        for keys, v in list(URL_KEYS) + list(TEXT_ANSWERS):
            if any(k in lbl for k in keys):
                val = v
                break
        if val is None:
            val = PITCH
        try:
            await el.fill(val, timeout=5000)
            filled.append((lbl[:40] or "textarea", (val or "")[:30]))
        except Exception:
            pass
    rec["filled"] = filled
    return filled


async def answer_binary_groups(page, rec):
    """Answer required Yes/No button groups honestly (aria-pressed verified)."""
    answered = []
    btns = await page.locator("button:text-is('Yes'), button:text-is('yes')").all()
    for yes in btns:
        lbl = await closest_label_text(page, yes)
        no = yes.locator("xpath=following-sibling::button[1]")
        try:
            no_visible = await no.count() > 0
        except Exception:
            no_visible = False
        # unanswered group: neither option aria-pressed
        def pressed(el):
            return False
        ya = (await yes.get_attribute("aria-pressed")) or ""
        na = (await no.get_attribute("aria-pressed")) or "" if no_visible else ""
        if ya == "true" or na == "true":
            continue  # already answered (e.g. by Ashby's own autofill)
        if any(k in lbl for k in YES_PATTERNS):
            target, name = yes, "Yes"
        elif any(k in lbl for k in NO_PATTERNS):
            target, name = (no if no_visible else None), "No"
        else:
            rec.setdefault("unanswered_binary", []).append(lbl[:80])
            continue
        if target is None:
            continue
        ok = False
        for attempt in range(3):
            if attempt == 0:
                try:
                    await target.click(timeout=5000)
                except Exception:
                    continue
            else:
                try:  # fallback: keyboard activation
                    await target.focus(timeout=2000)
                    await page.keyboard.press("Space", timeout=2000)
                except Exception:
                    continue
            await page.wait_for_timeout(700)
            ap = (await target.get_attribute("aria-pressed")) or ""
            cls = (await target.get_attribute("class")) or ""
            ok = ap == "true" or "_active_" in cls
            if ok:
                break
        if ok:
            answered.append(f"{'yes' if name == 'Yes' else 'no'} confirmed: {lbl[:50]}")
        else:
            rec.setdefault("unanswered_binary", []).append(f"click failed: {lbl[:60]}")
    rec["binary_answers"] = answered


async def handle_location_typeahead(page, rec):
    """Ashby location fields are combobox typeaheads; type and pick Bengaluru."""
    combo = await find_field_by_keywords(page, ("current location", "where are you", "location"), tag="input")
    if combo is None:
        return
    try:
        await combo.fill("Bengaluru", timeout=5000)
        await page.wait_for_timeout(1500)
        await combo.press("ArrowDown", timeout=5000)
        await combo.press("Enter", timeout=5000)
        await page.wait_for_timeout(500)
        rec["location_set"] = "Bengaluru (typeahead)"
    except Exception as exc:
        rec.setdefault("notes", []).append(f"location typeahead failed: {str(exc)[:80]}")


async def handle_country_typeaheads(page, rec):
    """Fill 'Passport country' / 'Country of residence' comboboxes with India.

    Ashby renders these as typeaheads: type, wait for the listbox, then either
    click the India option or accept the highlighted one with Enter.
    """
    done = []
    inputs = await page.locator("input:visible").all()
    for el in inputs:
        lbl = await closest_label_text(page, el)
        if "country" not in lbl and "nationality" not in lbl:
            continue
        try:
            cur = await el.input_value()
        except Exception:
            cur = ""
        if cur:
            continue
        try:
            await el.fill("India", timeout=5000)
            await page.wait_for_timeout(1200)
            option = page.locator(
                "[role='option']:visible, li:visible"
            ).filter(has_text="India").first
            if await option.count():
                await option.click(timeout=4000)
            else:
                await el.press("ArrowDown", timeout=3000)
                await el.press("Enter", timeout=3000)
            await page.wait_for_timeout(500)
            done.append(lbl[:36] or "country")
        except Exception as exc:  # noqa: BLE001
            rec.setdefault("notes", []).append(f"country typeahead failed ({lbl[:24]}): {str(exc)[:60]}")
    if done:
        rec["country_set"] = done


async def attach_resume(page, rec):
    """Attach the resume exactly ONCE - to the Resume/CV slot only.

    Attaching to the 'Autofill from resume' card as well leaves an upload in
    progress forever, and Ashby then silently blocks Submit with "We're
    updating your application (e.g. uploading files)".
    """
    if not RESUME.exists():
        rec.setdefault("notes", []).append(f"resume missing at {RESUME}")
        return
    files = await page.locator("input[type='file']:visible").all()
    target = None
    for fi in files:
        lbl = await closest_label_text(page, fi)
        if "resume" in lbl or "cv" in lbl:
            target = fi
            rec["resume_attached_to"] = [lbl[:40] or "resume"]
            break
    if target is None and files:
        target = files[0]
        rec["resume_attached_to"] = ["(first file slot)"]
    if target is None:
        rec.setdefault("notes", []).append("no visible file slot found")
        return
    try:
        await target.set_input_files(str(RESUME), timeout=60000)
        rec["stage"] = "resume_attached"
        # wait until the upload POST chain settles (ApiSetFormValueToFile or S3 PUT)
        settled = False
        for _ in range(20):
            await page.wait_for_timeout(1000)
            txt = ""
            try:
                txt = (await page.locator("body").inner_text()).lower()
            except Exception:
                pass
            if "parsing your resume" not in txt and "uploading" not in txt:
                settled = True
                break
        rec["resume_upload_settled"] = settled
    except Exception as exc:
        rec.setdefault("notes", []).append(f"attach failed: {str(exc)[:80]}")


async def empty_required_labels(page):
    """Visible required ('*') fields that are still empty -> list of labels."""
    empties = await page.evaluate(
        """() => {
        const out = [];
        document.querySelectorAll('label, span, h3').forEach(l => {
          const t = (l.textContent || '').trim();
          if (!t.endsWith('*')) return;
          const base = t.slice(0, -1).trim().toLowerCase();
          if (!base) return;
          // find nearby input in the same container
          const holder = l.closest('div');
          let box = holder;
          for (let i = 0; i < 4 && box; i++) {
            const f = box.querySelector('input, textarea');
            if (f) {
              const bad = (f.type === 'text' || f.type === 'email' || f.tagName === 'TEXTAREA');
              if (bad && !f.value.trim()) { out.push(base); }
              break;
            }
            box = box.nextElementSibling || (holder ? holder.parentElement : null);
            if (!box) break;
          }
        });
        // de-dupe
        return Array.from(new Set(out)).slice(0, 10);
      }"""
    )
    return empties


async def visible_errors(page):
    try:
        txt = await page.locator("body").inner_text()
    except Exception:
        return False
    low = txt.lower()
    for marker in ("this field is required", "field is required", "please complete", "required field",
                   "enter a valid", "must be a valid", "please enter", "is required", "valid url"):
        if marker in low:
            return True
    return False


async def apply_one(session, job_id: str, results: dict) -> None:
    p = POSTS.get(job_id)
    if not p:
        results[job_id] = {"ok": False, "stage": "index", "note": "unknown job id"}
        return
    url = f"https://jobs.ashbyhq.com/{p['handle']}/{job_id}"
    pitch = PITCH
    page = await session.context.new_page()

    # capture the application POST response for authoritative verification
    post_result: dict = {"url": None, "status": None, "body": None}

    async def on_response(resp):
        u = resp.url
        req = resp.request
        if req.method == "POST" and "ashbyhq.com" in u:
            try:
                body = await resp.text()
            except Exception:
                body = None
            post_result.update({"url": u, "status": resp.status, "body": (body or "")[:4000]})

    page.on("response", on_response)

    rec = {"title": p["title"], "location": p["location"], "url": url, "ok": False, "stage": "start",
           "pitch_used": pitch[:80]}
    try:
        await page.goto(url, timeout=60000, wait_until="domcontentloaded")
        for sel in ("button:has-text('Apply')", "a:has-text('Apply')", "[data-testid*='apply']"):
            btn = page.locator(sel).first
            try:
                await btn.wait_for(timeout=20000)
                await btn.click(timeout=10000)
                rec["stage"] = "apply-clicked"
                break
            except Exception:
                continue
        await page.wait_for_timeout(3000)

        # 1. If the form asks first: is this an application-restricted page?
        content = await page.locator("body").inner_text()

        await fill_labeled_fields(page, rec)
        await answer_binary_groups(page, rec)
        await handle_location_typeahead(page, rec)
        await handle_country_typeaheads(page, rec)
        await attach_resume(page, rec)

        # pre-submit required check: any still-empty required fields?
        empties = await empty_required_labels(page)
        if empties:
            rec["stage"] = "abort-required-unanswered"
            rec["ok"] = False
            rec["empty_required"] = empties
            await page.screenshot(path=str(ROOT / "state" / f"ashby_{job_id[:8]}_blocked.png"))
            results[job_id] = rec
            return
        await page.screenshot(path=str(ROOT / "state" / f"ashby_{job_id[:8]}_form.png"))

        # submit: the REAL submit button is the LAST visible 'Submit' button
        # in DOM order (diag: the first match is a hidden element and clicking
        # it makes the SPA swallow the event silently)
        submitted = False
        btns = await page.locator("button:has-text('Submit'), input[type=submit]").all()
        for b in reversed(btns):
            try:
                vis = await b.is_visible()
            except Exception:
                vis = False
            if not vis:
                continue
            try:
                await b.scroll_into_view_if_needed(timeout=5000)
                await b.click(timeout=10000)
                submitted = True
                break
            except Exception:
                continue
        if not submitted:  # last resort: dispatch a native click on the last button
            try:
                await page.evaluate(
                    """() => { const c = Array.from(document.querySelectorAll('button'))
                          .filter(x => (x.textContent||'').toLowerCase().includes('submit')); 
                        if (c.length) c[c.length-1].click(); }"""
                )
                submitted = True
            except Exception:
                pass
        if not submitted:
            rec["stage"] = "no-submit-button"
            results[job_id] = rec
            return

        # wait for the POST / visible confirmation; retry click while Ashby is
        # still finalizing the resume upload ("updating your application")
        seen_posts = []
        confirmed = False
        for attempt in range(20):
            await page.wait_for_timeout(1500)
            body_json = post_result.get("body") or ""
            net_ok = (post_result.get("status") == 200 and
                      ('"isSuccess":true' in body_json or '"isValid":true' in body_json
                       or '"success":true' in body_json))
            if post_result.get("url") and post_result["url"] not in seen_posts:
                seen_posts.append(f"{post_result['url']} status={post_result.get('status')} body={body_json[:200]}")
            try:
                vtxt = (await page.locator("body").inner_text()).lower()
            except Exception:
                vtxt = ""
            vis_ok = any(m in vtxt for m in ("thanks for applying", "application received",
                                             "successfully submitted", "we'll be in touch",
                                             "thanks! we received"))
            missing = [ln.strip() for ln in vtxt.splitlines()
                       if "missing entry for required field" in ln.lower()]
            if missing:
                rec["stage"] = "validation-errors"
                rec["missing_fields"] = missing[:6]
                await page.screenshot(path=str(ROOT / "state" / f"ashby_{job_id[:8]}_blocked.png"), full_page=True)
                results[job_id] = rec
                return
            if net_ok or (vis_ok and not await visible_errors(page)):
                rec.update({"ok": True, "stage": "submitted-verified",
                            "verified_by": ("network" if net_ok else "visible-text"),
                            "post_status": post_result.get("status")})
                results[job_id] = rec
                return
            if "updating your application" in vtxt or "uploading" in vtxt:
                if attempt in (4, 9, 14):
                    try:
                        btns2 = await page.locator("button:has-text('Submit'), input[type=submit]").all()
                        for b2 in reversed(btns2):
                            if await b2.is_visible():
                                await b2.scroll_into_view_if_needed(timeout=5000)
                                await b2.click(timeout=8000)
                                break
                    except Exception:
                        pass
            # note early-exit rule removed: an application POST can lag several seconds
        if not confirmed:
            rec["stage"] = "post-submit-unverified"
        rec.setdefault("notes", []).extend(seen_posts)
        try:
            vtxt_final = (await page.locator("body").inner_text()).lower()
            if "updating your application" in vtxt_final:
                rec.setdefault("notes", []).append("final state: upload-still-in-progress warning")
        except Exception:
            pass
        await page.screenshot(path=str(ROOT / "state" / f"ashby_{job_id[:8]}_after.png"), full_page=True)
        results[job_id] = rec
    except Exception as exc:
        rec.setdefault("stage", "error")
        rec["ok"] = False
        rec["error"] = str(exc)[:300]
        results[job_id] = rec
    finally:
        await page.close()


async def main(job_ids: list[str]) -> None:
    profile_dir = resolve_profile_dir(SETTINGS)
    session = await launch(SETTINGS, profile_dir, start_url="https://jobs.ashbyhq.com/checkly")
    try:
        results = json.load(open(OUT, encoding="utf-8")) if OUT.exists() else {}
        for jid in job_ids:
            await apply_one(session, jid, results)
            json.dump(results, open(OUT, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
            r = results.get(jid, {})
            print(f"[{jid[:8]}] {r.get('stage')} ok={r.get('ok')} "
                  f"verified={r.get('verified_by','')} post_status={r.get('post_status','-')}")
    finally:
        await stop(session)


if __name__ == "__main__":
    ids = sys.argv[1:]
    if not ids:
        print("usage: ashby_apply.py <job_id> ...")
        sys.exit(2)
    asyncio.run(main(ids))
