#!/usr/bin/env python3
"""Diagnose why the Oscilar/Ashby Submit click produces no POST.

Opens the form, fills it exactly like ashby_apply.py, then clicks Submit and
logs: every request URL+method, console messages, body-text changes.
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from wf_agent.browser import launch, resolve_profile_dir, stop  # noqa: E402
import ashby_apply as A  # noqa: E402

SETTINGS = A.SETTINGS
CAND = A.CAND
POSTS = A.POSTS
JID = "2288cde3-0012-4dc3-9ee1-6e68f997911b"


async def main() -> None:
    p = POSTS[JID]
    url = f"https://jobs.ashbyhq.com/{p['handle']}/{JID}"
    profile_dir = resolve_profile_dir(SETTINGS)
    session = await launch(SETTINGS, profile_dir, start_url="https://jobs.ashbyhq.com/checkly")
    page = await session.context.new_page()
    reqs: list[str] = []
    console: list[str] = []
    page.on("request", lambda r: reqs.append(f"{r.method} {r.url[:140]}"))
    page.on("console", lambda m: console.append(f"{m.type}: {m.text[:200]}"))
    try:
        await page.goto(url, timeout=60000, wait_until="domcontentloaded")
        btn = page.locator("button:has-text('Apply')").first
        await btn.wait_for(timeout=20000)
        await btn.click(timeout=10000)
        await page.wait_for_timeout(3000)

        await A.fill_labeled_fields(page, {})
        await A.answer_binary_groups(page, {})
        await A.attach_resume(page, {})
        empties = await A.empty_required_labels(page)
        print("empty required after fill:", empties)

        # binary toggles handled by the module (aria-pressed verified); no extra keys

        before = await page.locator("body").inner_text()
        # prove the button is reachable and attach an event probe
        probe = await page.evaluate(
            """() => {
              const b = Array.from(document.querySelectorAll('button'))
                .filter(x => (x.textContent||'').toLowerCase().includes('submit'))
                .pop();
              if (!b) return 'none';
              window.__clicks = 0;
              b.addEventListener('click', () => window.__clicks++);
              const st = getComputedStyle(b);
              return `btn=${(b.textContent||'').trim().slice(0,30)} disabled=${b.disabled}` +
                     ` ariaDisabled=${b.getAttribute('aria-disabled')}` +
                     ` pointer=${st.pointerEvents} opacity=${st.opacity}`;
            }"""
        )
        print("button probe:", probe)
        # real CDP pointer click this time
        btn2 = page.locator("button:has-text('Submit Application')").last
        try:
            await btn2.scroll_into_view_if_needed(timeout=5000)
            await btn2.click(timeout=10000)
            print("pointer click sent")
        except Exception as exc:
            print("pointer click failed:", str(exc)[:120])
        clicks = await page.evaluate("window.__clicks")
        print("probe counted clicks:", clicks)
        # (keep a JS click too as backup)
        # click via JS: bypass any hit-target interception weirdness
        js_ok = await page.evaluate(
            """() => {
              const cands = Array.from(document.querySelectorAll('button'))
                .filter(b => (b.textContent||'').toLowerCase().includes('submit')
                             && !b.disabled);
              if (!cands.length) return 'no-button';
              const b = cands[cands.length - 1];
              b.scrollIntoView({block: 'center'});
              b.click();
              return 'clicked:' + (b.textContent||'').trim().slice(0, 40);
            }"""
        )
        print("JS click:", js_ok)
        for i in range(24):
            await page.wait_for_timeout(2500)
            now = await page.locator("body").inner_text()
            if now != before:
                diff = set(now.split(chr(10))) ^ set(before.split(chr(10)))
                print(f"t+{(i+1)*2.5:.0f}s BODY CHANGED; diff sample:",
                      " | ".join(list(diff)[:6])[:400])
                before = now
            invalids = await page.evaluate(
                """() => {
                  const out = [];
                  document.querySelectorAll('[aria-invalid="true"]').forEach(e => {
                    out.push('aria-invalid: ' + (e.name || e.id || '') + ' val=' + (e.value||'').slice(0,40));
                  });
                  document.querySelectorAll('[class*=invalid], [class*=error], [class*=Error]')
                    .forEach(e => {
                      const t = (e.textContent||'').trim();
                      if (t && t.length < 120) out.push(e.tagName + '.' + (e.className||'').toString().slice(0,60) + ': ' + t.slice(0,80));
                    });
                  return out.slice(0, 20);
                }"""
            )
            if invalids:
                print(f"t+{(i+1)*2.5:.0f}s invalid/error elements:")
                for x in invalids:
                    print("   ", x[:150])
        print("--- requests (POST only) ---")
        for r in reqs:
            if r.startswith("POST"):
                print(r)
        print("--- console (warnings/errors) ---")
        for c in console:
            if not c.startswith(("log", "debug", "info")):
                print(c)
        if not console:
            print("(none captured)")
        await page.screenshot(path=str(ROOT / "state" / "oscilar_diag.png"), full_page=True)
    finally:
        await stop(session)


if __name__ == "__main__":
    asyncio.run(main())
