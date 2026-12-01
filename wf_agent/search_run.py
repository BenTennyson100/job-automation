"""READ-ONLY search-only run: collect listings, screen, report. Never applies.

Isolation guarantee (tested): this module must not import anything from the
application-flow module, and its code path contains no form-filling or
submission logic of any kind. It only navigates ordinary search and listing
pages and reads visible text.

Behaviour:
- opens the dedicated persistent profile only, after the single-instance lock
- verifies login with a read-only check (no CAPTCHA workarounds; missing
  auth stops the run cleanly with manual instructions)
- uses configured search URLs, bounded scroll rounds, runtime deadline
- screens against the candidate profile (same rules as the application flow)
- reads each eligible listing's detail page (ordinary navigation) and
  extracts visible salary / experience information
- hard cap of five listings processed per run
- records results in state/search_seen.json (status 'viewed') so repeated
  search runs skip known listings; 'viewed' never blocks applications
- writes a structured JSON report plus a readable summary
"""
from __future__ import annotations

import asyncio
import time
import uuid
from pathlib import Path
from urllib.parse import urljoin

from .browser import launch, resolve_profile_dir, stop
from .history import History
from .lock import acquire_lock, release_lock
from .reporting import RunReport
from .runner import MAX_JOBS_PER_RUN, Deadline
from .screening import (
    experience_barrier,
    parse_monthly_usd,
    screen,
)
from .search import collect_from_fixture, collect_live

LAST_SEARCH_SUMMARY = "state/last_search_summary.txt"


class SearchLoginMissing(Exception):
    pass


async def _verify_login_readonly(page, settings: dict, log) -> None:
    """Read-only auth check: visible CTAs + feed redirect. No clicks, ever."""
    await page.goto("https://wellfound.com/jobs", wait_until="domcontentloaded", timeout=_ms(settings))
    await page.wait_for_timeout(2500)
    top = (await page.evaluate("document.body?.innerText.slice(0, 600) || ''")) or ""
    cta_hit = any(s in top.lower() for s in ("log in", "sign up", "sign in"))
    await page.goto("https://wellfound.com/feed", wait_until="domcontentloaded", timeout=_ms(settings))
    await page.wait_for_timeout(1500)
    auth_redirect = any(h in page.url.lower() for h in ("login", "signin", "signup", "/auth"))
    if cta_hit or auth_redirect:
        raise SearchLoginMissing(
            "Wellfound session is not authenticated. Run `python run_wellfound.py login` "
            "manually, log in inside the agent browser window, then retry the search. "
            "This command stops here - it never attempts workarounds."
        )
    log("session verified: authenticated (feed stays, no auth CTAs)")


async def _read_detail(page, listing, settings: dict, log) -> dict:
    """Ordinary navigation to the listing page; read visible text only."""
    try:
        await page.goto(listing.url, wait_until="domcontentloaded", timeout=_ms(settings))
        await page.wait_for_timeout(2000)
        text = (await page.evaluate("document.body?.innerText.slice(0, 6000) || ''")) or ""
    except Exception as exc:  # detail page failed to load; keep summary info
        log(f"detail page failed for {listing.url}: {type(exc).__name__}")
        return {"detail_visited": True, "detail_error": f"{type(exc).__name__}: {exc}"}
    barrier = experience_barrier(listing.__class__(url=listing.url, title=listing.title, company=listing.company,
                                                    location_text=listing.location_text,
                                                    salary_text=_salary_from_text(text, listing.salary_text),
                                                    description_excerpt=text))
    monthly = parse_monthly_usd(_salary_from_text(text, listing.salary_text))
    return {
        "detail_visited": True,
        "experience_barrier": barrier or None,
        "monthly_usd_estimate": monthly,
        "remote_mentions": "remote" in text[:2000].lower(),
        "page_excerpt": text[:400],
    }


def _salary_from_text(text: str, fallback: str) -> str:
    import re

    m = re.search(r"(\$\s?[\d.,]+\.?\d*\s?k?\s?[-–to&]+\s?\$?\s?[\d.,]+\.?\d*\s?k?)", text)
    if not m:
        m = re.search(r"(\$\s?[\d.,]+\.?\d*\s?k?)", text)
    return m.group(1) if m else fallback


def _is_viewed_before(url: str, seen: History, history: History) -> str:
    rec = seen.was_processed(url) or history.was_processed(url)
    if rec is not None:
        return f"seen before ({rec.status or 'record'} {rec.timestamp})"
    return ""


async def run_search_async(
    root: Path,
    settings: dict,
    profile: dict,
    *,
    dry_run: bool = False,
    requested_limit: int = MAX_JOBS_PER_RUN,
    max_runtime_minutes: float | None = None,
    search_urls: list[str] | None = None,
    skip_detail_pages: bool = False,
    fixture_search: Path | None = None,
) -> dict:
    state_dir = root / "state"
    run_id = f"sr_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
    lock_state, lock_path = acquire_lock(root)
    if not lock_state.acquired:
        return {"ok": False, "block_reason": f"Not started: {lock_state.reason}"}

    report = RunReport(run_id, state_dir, mode="search-dry" if dry_run else "search")
    seen = History(state_dir / "search_seen.json")       # non-blocking, 'viewed'
    history = History(state_dir / "history.json")        # blocking app history
    minutes = float(settings.get("max_runtime_minutes", 45) if max_runtime_minutes is None else max_runtime_minutes)
    deadline = Deadline(minutes)
    limit = min(MAX_JOBS_PER_RUN, max(1, int(requested_limit)))
    session = None
    stop_reason = "completed"
    try:
        report.log(f"search {run_id} | mode={report.mode} | cap {limit} | <= {minutes:g} min")
        if dry_run:
            fixture = fixture_search
            if fixture is None:
                raise RuntimeError("dry-run requires fixture_search parameter pointing at fixtures/sample_search.html")
            candidates = collect_from_fixture(fixture, want=limit * 3)
            report.log(f"dry-run: {len(candidates)} cards from {fixture.name}")
        else:
            profile_dir = resolve_profile_dir(settings)
            session = await launch(settings, profile_dir, start_url="https://wellfound.com/jobs")
            await _verify_login_readonly(session.page, settings, report.log)
            urls = search_urls or profile.get("search_urls") or ["https://wellfound.com/jobs"]
            candidates = await collect_live(session.page, urls, want=limit * 3, settings=settings, log=report.log)
            if not candidates:
                raise RuntimeError(
                    "no job cards rendered from the configured search URLs; copy fresh filtered URLs "
                    "from Wellfound into config/candidate.json -> search_urls and retry"
                )

        processed = 0
        summaries: list[str] = []
        for listing in candidates:
            if processed >= limit:
                stop_reason = f"search cap reached ({processed} listings processed)"
                break
            if deadline.expired():
                stop_reason = "runtime limit reached"
                break

            skip_flag, skip_reason = history.should_skip(listing.url)
            if not skip_flag:
                seen_before = _is_viewed_before(listing.url, seen, history)
                if seen_before:
                    skip_flag, skip_reason = True, seen_before
            if skip_flag:
                report.log(f"skip (duplicate) {listing.url} -> {skip_reason}")
                report.add_job(listing.url, "skipped", None, listing.title, listing.company, skip_reason)
                continue

            decision = screen(listing, profile, float(profile.get("min_remote_monthly_usd", 800)))
            details: dict = {"detail_visited": False}
            if decision.eligible and not dry_run and not skip_detail_pages and session is not None:
                details = await _read_detail(session.page, listing, settings, report.log)
                if details.get("experience_barrier"):
                    report.log(f"detail check: {listing.url} -> {details['experience_barrier']}")
            processed += 1

            status = "viewed"
            report.add_job(listing.url, status, decision, listing.title, listing.company, decision.reason, details)
            try:
                seen.record(listing.url, status="noted", run_id=run_id, title=listing.title,
                            company=listing.company, reason="viewed via read-only search")
            except Exception:
                pass
            summaries.append(_line(listing, decision, details))

        summary_path = state_dir / "last_search_summary.txt"
        summary_path.write_text("\n".join(summaries) or "(no listings processed)", encoding="utf-8")
    except SearchLoginMissing as exc:
        stop_reason = f"stopped: login missing - {exc}"
    except TimeoutError as exc:
        stop_reason = f"runtime limit reached: {exc}"
    except Exception as exc:  # noqa: BLE001 - stop cleanly, never restart
        stop_reason = f"stopped cleanly ({type(exc).__name__}: {exc})"
    finally:
        if session is not None:
            report.log("closing this run's browser session only")
            await stop(session)
        release_lock(lock_path)

    report.finish(stop_reason)
    return {"ok": True, "run_id": run_id, "stop_reason": stop_reason,
            "report": report.data, "summary_path": str(root / LAST_SEARCH_SUMMARY)}


def run_search(root: Path, settings: dict, profile: dict, **kwargs) -> dict:
    return asyncio.run(run_search_async(root, settings, profile, **kwargs))


def _line(listing, decision, details: dict) -> str:
    barrier = details.get("experience_barrier") or "-"
    comp = details.get("monthly_usd_estimate")
    comp_txt = f"${comp:.0f}/mo est." if comp else "-"
    return (f"{listing.title or '-'} | {listing.company or '-'} | {listing.location_text or '-'} | "
            f"{listing.salary_text or comp_txt} | exp-barrier: {barrier} | {decision.reason or 'eligible'}\n"
            f"  {listing.url}")
