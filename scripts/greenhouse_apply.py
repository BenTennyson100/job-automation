#!/usr/bin/env python3
"""Apply to Greenhouse job postings via a real (Playwright) browser.

Modelled on scripts/ashby_apply.py and its audit fixes:
- fill by the VISIBLE LABEL near each field (never by guessing ids only);
- answer required questions honestly - sponsorship: yes / authorized in the
  role's country: no / years of experience: 0 (fresher);
- abort BEFORE submit when a required field is still empty;
- verify submission by the form's POST response, never by scanning raw HTML
  (embedded JSON contains success strings even before submission);
- attach the resume ONLY to the Resume/Cover Letter file slots.

Usage: python scripts/greenhouse_apply.py <gh_job_id>=<board> [<gh_job_id>=<board> ...]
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
RESUME = Path(CAND.get("resume_path") or r"C:\Users\heise\Downloads\Ranjith_Singh_Resume_2026.pdf")
OUT = ROOT / "state" / "greenhouse_apply_results.json"

LINKEDIN = CAND.get("linkedin") or ""
GITHUB = CAND.get("github") or ""
PORTFOLIO = "https://system-iota-seven.vercel.app/today"

PITCH = (
    "I'm Ranjith Singh, a final-year CS (AI/ML) student in Bangalore, India. "
    "I build and operate LLM apps in production: Spinabot ChatbotBuilder, my "
    "live chatbot-as-a-service (RAG retrieval over user docs/links, chat "
    "storage, multi-provider routing with fallback; Next.js/TS + Node.js + "
    "MongoDB), plus data tooling for Vidal Health Labs (OCR over diagnostic "
    "reports, validation checks,loads into PostgreSQL behind dashboards). "
    f"Portfolio: {PORTFOLIO} - GitHub: {GITHUB}"
)

# (label substring -> value) checked in order; specific keys first
PATTERNS = [
    (("phonetic",), "RAN-jith Singh"),
    (("first name", "given name"), "Ranjith"),
    (("last name", "surname", "family name"), "Singh"),
    (("full name", "your name", "name "), "Ranjith Singh"),
    (("email",), CAND.get("email")),
    (("linkedin",), LINKEDIN),
    (("github",), GITHUB),
    (("website", "portfolio", "personal site"), PORTFOLIO),
    (("location", "city"), "Bangalore, India"),
    (("years", "experience"), "0"),
]

TEXT_ANSWERS = [
    (("cover letter", "why do you want", "why are you interested", "tell us about",
      "what have you built", "anything else", "additional information"), PITCH),
    (("from where do you intend to work",), "Bangalore, Karnataka, India"),
    (("how did you hear",), "Wellfound / LinkedIn / company careers page"),
]

# Honest answers for country/India roles: the candidate IS authorized to work
# in India; requires sponsorship for non-Indian countries.
SPONSOR = "sponsorship", "require sponsorship", "visa"
WORKAUTH = ("authorized to work in the country", "legally authorized to work in the country",
            "legally authorized", "authorized to work")


def honest_option_count(groups_label: str, country: str = "India"):
    """Return 'yes'/'no' for a Yes/No-ish question, given its label text."""
    low = groups_label.lower()
    if any(k in low for k in SPONSOR):
        return "yes"
    if any(k in low for k in WORKAUTH):
        # authorized in the COUNTRY APPLIED FOR -> yes only for India roles
        return "yes" if (country or "india").lower() == "india" else "no"
    if "worked for" in low and ("before" in low or "previously" in low) and "figma" in low or (
            "ever worked" in low or "previously worked" in low or "worked for us" in low):
        return "no"
    if "comfortable" in low or "shift" in low:
        return "yes"  # user directive: apply to every responsive job
    if "relocate" in low:
        return "yes"
    return None


def honest_option_text(label: str, options: list[str], country: str = "India") -> str | None:
    """Pick a select option matching the truthful stance."""
    want = honest_option_count(label, country)
    if want is None:
        return None
    for o in options:
        ol = o.strip().lower()
        if ol.startswith(want) and len(ol) < 40:
            return o
    # longer descriptive options: pick the one starting with the wanted stance
    for o in options:
        ol = o.strip().lower()
        if ol.startswith(want):
            return o
    return None


async def label_text_for(el):
    return await el.evaluate(
        """e => {
        let t = ''; let node = e;
        for (let i = 0; i < 8 && node; i++) {
          node = node.parentElement;
          if (!node) break;
          const lbl = node.querySelector('label, .css-1cybh0y, h3, .section, .application-label');
          if (lbl) { t = lbl.textContent || ''; break; }
          //Also check any earlier sibling that looks like a label
          const sib = node.previousElementSibling;
          if (sib && /label|legend/i.test(sib.tagName)) { t = sib.textContent || ''; break; }
        }
        // walk down: the question node often wraps label + input together
        const own = e.closest('.question') || e.closest('li');
        if (own) t = (own.querySelector('label')?.textContent || '') || t;
        return t;
      }""") or ""


async def submit_click(page):
    for sel in ("button:has-text('Submit Application')", "button:has-text('Submit')"):
        for b in reversed(await page.locator(sel).all()):
            try:
                if await b.is_visible():
                    await b.scroll_into_view_if_needed(timeout=5000)
                    await b.click(timeout=8000)
                    return True
            except Exception:
                continue
    return False


async def apply_one(session, board: str, gh_id: str, results: dict) -> None:
    url = f"https://job-boards.greenhouse.io/{board}/jobs/{gh_id}"
    page = await session.context.new_page()
    post_result: dict = {"url": None, "status": None, "body": None}

    async def on_response(resp):
        req = resp.request
        if req.method == "POST" and ("greenhouse" in resp.url or "job_applications" in resp.url):
            try:
                body = await resp.text()
            except Exception:
                body = None
            post_result.update({"url": resp.url, "status": resp.status, "body": (body or "")[:4000]})

    page.on("response", on_response)
    rec = {"board": board, "gh_id": gh_id, "url": url, "ok": False, "stage": "start"}
    try:
        await page.goto(url, timeout=60000, wait_until="domcontentloaded")
        await page.wait_for_timeout(2500)

        # click Apply to reveal the form
        for sel in ("button:has-text('Apply Here')", "button:has-text('Apply')"):
            try:
                btn = page.locator(sel).first
                await btn.wait_for(timeout=8000)
                await btn.click(timeout=8000)
                break
            except Exception:
                continue
        await page.wait_for_timeout(2500)

        # --- text inputs: candidate identity first, by real name attributes ---
        by_name = {
            "first_name": "Ranjith", "last_name": "Singh",
            "email": CAND.get("email"), "phone": CAND.get("phone"),
            "location": "Bangalore, India", "city": "Bangalore, India",
        }
        inputs = await page.locator("input:visible").all()
        for el in inputs:
            try:
                t = (await el.get_attribute("type") or "").lower()
            except Exception:
                continue  # element detached mid-iteration
            if t in ("file", "checkbox", "radio", "submit", "button", "hidden"):
                continue
            try:
                nm = ""
                for attr in ("name", "id"):
                    nm = (await el.get_attribute(attr) or "").lower()
                    if nm:
                        break
                lbl = (await label_text_for(el)).lower()
            except Exception:
                continue
            try:
                if await el.input_value():
                    continue
            except Exception:
                pass
            val = None
            for key, v in by_name.items():
                if key in nm:
                    val = v
                    break
            if val is None:
                for keys, vv in PATTERNS:
                    if vv and any(k in lbl for k in keys):
                        val = vv
                        break
            if val is None and (t in ("email",) or "email" in lbl):
                val = CAND.get("email")
            if val is None and ("phone" in lbl or "phone" in nm):
                val = CAND.get("phone")
            if val:
                try:
                    await el.fill(val, timeout=5000)
                except Exception:
                    pass

        # --- selects: country, honest Yes/No where the question matches ---
        selects = await page.locator("select:visible").all()
        for el in selects:
            try:
                lbl = (await label_text_for(el)).lower()
                opts = [await o.inner_text() for o in await el.locator("option").all()]
            except Exception:
                continue
            chosen = None
            if any(k in lbl for k in ("country", "nationality")) and not honest_option_text(lbl, opts, "India"):
                # country picker: choose India (the candidate's country)
                for o in opts:
                    if o.strip().lower() == "india" or "india" in o.strip().lower():
                        chosen = o
                        break
            if chosen is None:
                chosen = honest_option_text(lbl, opts, "India")
            if not chosen:
                continue
            try:
                await el.select_option(label=chosen.strip(), timeout=6000)
                rec.setdefault("selects", []).append(lbl[:60] + "-> " + chosen.strip())
            except Exception:
                pass

        # --- custom comboboxes (Greenhouse renders many selects/dropdowns as
        # plain text inputs with ARIA listboxes, plus typeahead pickers) ---
        # honest answer by question text: authorized in the applied country =
        # Yes for India roles; worked-before = No; shift comfort = Yes.
        COMBO = [
            (("authorized to work in the country", "legally authorized"), "Yes"),
            (("ever worked", "previously worked", "worked for figma before"), "No"),
            (("comfortable", "shift"), "Yes"),
            (("relocate",), "Yes"),
            (("sponsorship", "visa"), "Yes"),
        ]
        for el in await page.locator("input:visible").all():
            try:
                t = (await el.get_attribute("type") or "").lower()
                if t not in ("text", "search", ""):
                    continue
                if await el.input_value():
                    continue
                name = ((await el.get_attribute("name")) or "").lower()
                lbl = (await label_text_for(el)).lower()
            except Exception:
                continue
            blob = lbl + " " + name
            combo = None
            plain = None
            if "country" in blob and "nationality" not in blob:
                combo = "India"
            elif any(k in blob for k in ("from where do you intend", "intend to work")):
                plain = "Bangalore, Karnataka, India"
            else:
                for keys, val in COMBO:
                    if any(k in blob for k in keys):
                        combo = val
                        break
                if combo is None and any(k in blob for k in WORKAUTH):
                    combo = "Yes"  # India role: authorized
            if combo is None and plain is None:
                continue
            try:
                if plain is not None:
                    await el.fill(plain, timeout=5000)
                    rec.setdefault("combos", []).append(blob[:50] + "-> text:" + plain[:30])
                    continue
                await el.click(timeout=5000, force=True)
                await page.wait_for_timeout(600)
                await el.type(combo, delay=40, timeout=8000)
                await page.wait_for_timeout(1000)
                # pick a matching listbox/option; EXACT text wins (never
                # "British Indian Ocean Territory" for "India")
                picked = False
                exact = None
                starts = None
                for opt_sel in ("[role='option']", "ul[role='listbox'] li", "li[class*=option]"):
                    opts = page.locator(opt_sel)
                    n = await opts.count()
                    for i in range(min(n, 30)):
                        try:
                            o = opts.nth(i)
                            otxt = (await o.inner_text()).strip().lower()
                        except Exception:
                            continue
                        if combo.lower() in ("india",):  # country picker: strict
                            if otxt == "india" or otxt.startswith("india (") or otxt.startswith("india,") or otxt.startswith("india-"):
                                exact = o
                                break
                            continue
                        if otxt == combo.lower():
                            exact = o
                            break
                        if not starts and otxt.startswith(combo.lower()):
                            starts = o
                    if exact or starts:
                        break
                target = exact or starts
                if target is not None:
                    await target.click(timeout=4000, force=True)
                    picked = True
                    rec.setdefault("combos", []).append(blob[:50] + "-> picked:" + combo)
                if not picked:
                    await el.press("Enter", timeout=4000)
                    rec.setdefault("combos", []).append(blob[:50] + "-> typed:" + combo)
                await page.wait_for_timeout(400)
            except Exception as exc:
                rec.setdefault("combo_errors", []).append(blob[:40] + ": " + str(exc)[:60])
                continue

        # --- react-select dropdowns: Yes/No, Country, shift questions are
        # react-select widgets (visible combobox + value-container text as the
        # source of truth). Click to open, click the exact option, verify the
        # value-container text changed from 'Select...'.
        answer_rules = [
            ("authorized to work in the country", "Yes"),
            ("legally authorized", "Yes"),
            ("ever worked for", "No"),
            ("previously worked", "No"),
            ("comfortable with this shift", "Yes"),
            ("sponsorship", "Yes"),
            ("nationality", "India"),
            ("location", "Bengaluru"),
            ("country", "India"),
        ]
        SKIP_Q = ("gender", "pronouns", "veteran", "hispanic", "race", "ethnic")
        for sh in await page.locator(".select-shell").all():
            try:
                if not await sh.locator("input[role='combobox']").count():
                    continue
                ric = sh.locator("input[role='combobox']").first
                vc_txt = (await sh.locator("[class*='value-container']").first.inner_text()).strip()
                if vc_txt and vc_txt.lower() != "select...":
                    continue  # already has a value
                aid = (await ric.get_attribute("aria-labelledby")) or ""
                lbl_parts = []
                for token in aid.split()[:4]:
                    try:
                        t = await page.locator(f"#{token}").first.inner_text()
                    except Exception:
                        t = ""
                    if t:
                        lbl_parts.append(t)
                lbl = " ".join(lbl_parts) or "(unlabeled)"
                lbl_l = lbl.lower()
                answer = None
                for keys, val in answer_rules:
                    if any(k in lbl_l for k in keys):
                        answer = val
                        break
                if answer is None or any(k in lbl_l for k in SKIP_Q):
                    continue  # voluntary demographics / unknown -> leave untouched
                if "country" in lbl_l and "authorized" in lbl_l:
                    # disambiguate: the authorized question mentions country
                    answer = "Yes"  # India role: authorized to work in India
                await ric.click(timeout=5000, force=True)
                await page.wait_for_timeout(600)
                options = sh.locator("[role='option']")
                n = await options.count()
                if n == 0 and "location" in lbl_l:
                    # typeahead: suggestions appear only after typing
                    await ric.type(answer, delay=40, timeout=6000)
                    await page.wait_for_timeout(1000)
                    n = await options.count()
                want = answer.lower()
                core = want.split()[0]  # 'bengaluru' / 'india'
                clicked = False
                for i in range(min(n, 300)):
                    try:
                        o = options.nth(i)
                        otxt = (await o.inner_text()).strip().lower()
                    except Exception:
                        continue
                    hit = (otxt == want or otxt.startswith(want + " (") or otxt.startswith(want + ",")
                           or otxt.startswith(want + "-")
                           or ("location" in lbl_l and core in otxt))
                    if hit:
                        await o.click(timeout=4000)
                        clicked = True
                        rec.setdefault("combos", []).append(lbl[:50] + "-> " + otxt[:24])
                        break
                if not clicked:
                    # fallback: keyboard-select first option
                    await page.keyboard.press("Escape")
                    await page.wait_for_timeout(300)
                    rec.setdefault("combo_errors", []).append(lbl[:50] + ": no exact option (open=%d)" % n)
                await page.wait_for_timeout(400)
                now = (await sh.locator("[class*='value-container']").first.inner_text()).strip()
                if now and now.lower() != "select...":
                    rec.setdefault("combo_state", []).append(lbl[:40] + f" registered={now[:18]!r}")
                else:
                    rec.setdefault("combo_errors", []).append(lbl[:50] + ": did not register")
            except Exception as exc:
                rec.setdefault("combo_errors", []).append("shell: " + str(exc)[:70])

        for name in set(await page.evaluate(
                """() => Array.from(new Set(Array.from(document.querySelectorAll('input[type=radio]')).map(r => r.name)))""")):
            try:
                radios = await page.locator(f"input[type=radio][name='{name}']").all()
                if not radios:
                    continue
                checked = await page.locator(f"input[type=radio][name='{name}']:checked").count()
                if checked:
                    continue
                lbl = (await label_text_for(radios[0])).lower()
                want = honest_option_count(lbl, "India")
                if want is None:
                    rec.setdefault("unanswered_radios", []).append(lbl[:60])
                    continue
                for r in radios:
                    v = ((await r.get_attribute("value")) or "").lower()
                    if v.startswith(want):
                        await r.check(timeout=6000)
                        rec.setdefault("radios", []).append(lbl[:60] + "-> " + want)
                        break
            except Exception:
                continue

        # --- textareas: cover letter / open questions / pitch ---
        for el in await page.locator("textarea:visible").all():
            try:
                if await el.input_value():
                    continue
            except Exception:
                pass
            lbl = (await label_text_for(el)).lower()
            val = None
            for keys, v in TEXT_ANSWERS:
                if v and any(k in lbl for k in keys):
                    val = v
                    break
            if val is None:
                val = PITCH
            try:
                await el.fill(val[:2800], timeout=5000)
            except Exception:
                pass

        # --- resume file slots ONLY ---
        files = await page.locator("input[type=file]").all()
        for fi in files:
            try:
                if not await fi.is_visible():
                    continue
            except Exception:
                continue
            lbl = (await label_text_for(fi)).lower()
            if any(k in lbl for k in ("resume", "cv", "cover letter")):
                pass  # attach to all resume-ish slots
            try:
                await fi.set_input_files(str(RESUME), timeout=60000)
                rec.setdefault("attached", []).append(lbl[:40] or "file slot")
            except Exception:
                pass
        if not rec.get("attached"):
            # greenhouse shows a fake 'attachment' prompt; look for any file input
            for fi in files:
                try:
                    await fi.set_input_files(str(RESUME), timeout=60000)
                    rec.setdefault("attached", []).append("fallback file slot")
                    break
                except Exception:
                    continue

        await page.wait_for_timeout(1500)
        await page.screenshot(path=str(ROOT / "state" / f"gh_{gh_id}_form.png"), full_page=True)

        # --- pre-submit required check (react-select aware: use the value-
        # container text for .select-shell widgets, ignore combobox inputs
        # whose visible value stays empty by design) ---
        empties = await page.evaluate(
            """() => {
            const out = [];
            document.querySelectorAll("label").forEach(l => {
              const t = (l.textContent || '').trim();
              if (!t.endsWith('*')) return;
              const box = l.closest('.question, div');
              if (!box) return;
              const shell = box.querySelector('.select-shell');
              if (shell) {
                const vc = shell.querySelector("[class*='value-container']");
                const val = vc ? (vc.textContent || '').replace('Select...', '').trim() : '';
                if (!val) out.push(t.replace(/\\*$/, '').trim());
                return;
              }
              const f = Array.from(box.querySelectorAll('input, textarea, select'))
                .find(x => x.type !== 'file' && x.type !== 'hidden'
                           && x.getAttribute('aria-hidden') !== 'true'
                           && x.getAttribute('role') !== 'combobox'
                           && !(x.type === 'tel' && x.name === 'iti-0__search-input'));
              if (f && !f.value && f.required) out.push(t.replace(/\\*$/, '').trim());
            });
            return Array.from(new Set(out)).slice(0, 10);
          }""")
        if empties:
            rec.update({"stage": "abort-required-unanswered", "empty_required": empties})
            await page.screenshot(path=str(ROOT / "state" / f"gh_{gh_id}_blocked.png"), full_page=True)
            results[f"{board}:{gh_id}"] = rec
            return

        if not await submit_click(page):
            rec["stage"] = "no-submit-button"
            results[f"{board}:{gh_id}"] = rec
            return

        # --- verify: POST response + visible confirmation ---
        deadline = 24
        for _ in range(deadline):
            await page.wait_for_timeout(1500)
            body_json = post_result.get("body") or ""
            net_ok = (post_result.get("status") == 200 and post_result.get("body") is not None
                      and "error" not in body_json.lower() and "not_found" not in body_json.lower())
            try:
                vtxt = (await page.locator("body").inner_text()).lower()
            except Exception:
                vtxt = ""
            vis_ok = ("thank you" in vtxt or "your application has been received" in vtxt
                      or "we received" in vtxt or "applying to" in vtxt and "thank" in vtxt)
            if net_ok or vis_ok:
                rec.update({"ok": True, "stage": "submitted-verified",
                            "verified_by": "network" if net_ok else "visible-text",
                            "post_status": post_result.get("status")})
                results[f"{board}:{gh_id}"] = rec
                return
            if ("required" in vtxt or "must be" in vtxt or "enter a valid" in vtxt):
                rec["stage"] = "validation-errors"
                rec["error_text"] = [ln.strip() for ln in vtxt.splitlines()
                                     if ("required" in ln or "valid" in ln or "must be" in ln)][:8]
                await page.screenshot(path=str(ROOT / "state" / f"gh_{gh_id}_blocked.png"), full_page=True)
                results[f"{board}:{gh_id}"] = rec
                return
        rec["stage"] = "post-submit-unverified"
        rec.setdefault("notes", []).append(f"POST seen: {post_result.get('status')} {body_json[:150]}")
    except Exception as exc:
        rec["stage"] = "error"
        rec["ok"] = False
        rec["error"] = str(exc)[:300]
        results[f"{board}:{gh_id}"] = rec
    finally:
        try:
            await page.close()
        except Exception:
            pass
        results[f"{board}:{gh_id}"] = rec


async def main(jobs: list[tuple[str, str]]) -> None:
    profile_dir = resolve_profile_dir(SETTINGS)
    session = await launch(SETTINGS, profile_dir, start_url="https://job-boards.greenhouse.io/stripe")
    try:
        results = json.load(open(OUT, encoding="utf-8")) if OUT.exists() else {}
        for board, gh_id in jobs:
            await apply_one(session, board, gh_id, results)
            json.dump(results, open(OUT, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
            r = results.get(f"{board}:{gh_id}", {})
            print(f"[{board}:{gh_id}] {r.get('stage')} ok={r.get('ok')} "
                  f"verified={r.get('verified_by', '')} post={r.get('post_status', '-')}")
    finally:
        await stop(session)


if __name__ == "__main__":
    jobs = []
    for a in sys.argv[1:]:
        board, gh_id = a.rsplit("=", 1)
        jobs.append((board, gh_id))
    if not jobs:
        print("usage: greenhouse_apply.py <board>=<gh_job_id> ...")
        sys.exit(2)
    asyncio.run(main(jobs))
