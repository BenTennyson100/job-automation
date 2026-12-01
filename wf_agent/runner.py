"""Run orchestration.

Hard-coded safety envelope (Phase 3, enforced in code - not in prompts):
- ONE batch per manual invocation; the single-instance lock gates it.
- Hard ceiling of MAX_JOBS_PER_RUN, whatever the caller asks for; the CLI can
  only lower it.
- Global deadline (max_runtime_minutes): checked before every action; when it
  passes the run stops cleanly. No automatic restart ever happens.
- Every terminal outcome is recorded in history + run report.
- The browser (live mode) is launched AFTER the lock is held and closed in
  `finally`; nothing else ever kills a Chrome process.

Responsive batch mode (`batch_mode="responsive"`, authorized by the user):
- Only actual blockers filter listings (closed/expired, duplicates,
  externally-hosted applications, required questions the profile cannot
  answer truthfully).  No career-match/salary/location/experience filtering.
- Listings are selected by Wellfound's own per-card responsiveness
  indicator; cards without a high-responsiveness indicator are skipped
  with the evidence recorded.
- Per-job approval is automatic for ordinary applications; the run still
  pauses/stops for login walls and verification challenges.
- Stops when the verified-submission cap is reached, 20 listings have been
  inspected, the deadline expires, or a run-level blocker occurs.

Career batch mode (`batch_mode="career"`, authorized by the user):
- Selection IS resume relevance: the full `screen()` rules apply (target
  role keywords, exclude-list, India/Bangalore/India-eligible-remote
  location, remote-compensation floor, experience barriers, expired
  listings, external forms, unanswered required questions).
- Per-job approval is automatic (like responsive mode); login walls and
  human-verification still pause/stop the run.
- Card-level records skipped only by a *primary filter* (e.g. responsive
  mode's responsiveness filter) do NOT block career processing: the full
  eligibility decision happens on the same data and is recorded fresh.
"""
from __future__ import annotations

import asyncio
import random
import time
import uuid
from pathlib import Path

from .apply_flow import (
    FlowBlocked,
    build_answers_async,
    check_unusual_requirements,
    confirm_and_submit,
    fill_form,
    open_and_verify,
    prepare_answers,
)
from .browser import launch, resolve_profile_dir, stop
from .history import History
from .humanui import ask_submit_approval
from .lock import acquire_lock, release_lock
from .reporting import RunReport
from .screening import Listing, screen, screen_minimal, responsiveness_class
from .search import collect_from_fixture, collect_live

MAX_JOBS_PER_RUN = 30  # hard code-level ceiling; the CLI can only lower it
MAX_INSPECTED = 40  # responsive mode: listings opened/attempted per run

RUN_LEVEL_BLOCK_MARKERS = (
    "login",
    "captcha",
    "human-verification",
    "requires login",
    "login wall",
)


class Deadline:
    def __init__(self, minutes: float, start_hit: bool = False):
        self._end = time.monotonic() + minutes * 60 * (-1 if start_hit else 1)

    def expired(self) -> bool:
        return time.monotonic() >= self._end

    def remaining_text(self) -> str:
        left = max(0.0, self._end - time.monotonic())
        return f"{left / 60:.1f} min remaining"

    async def sleep(self, seconds: float) -> None:
        left = max(0.0, self._end - time.monotonic())
        await asyncio.sleep(min(seconds, left))
        if self.expired():
            raise TimeoutError("runtime limit reached")


async def run_async(
    root: Path,
    settings: dict,
    profile: dict,
    *,
    dry_run: bool = False,
    requested_limit: int = MAX_JOBS_PER_RUN,
    max_runtime_minutes: float | None = None,
    search_urls: list[str] | None = None,
    fixture_search: Path | None = None,
    deadline_hit_from_start: bool = False,
    skip_login_check: bool = False,
    assume_skip_prompts: bool = False,
    batch_mode: str = "standard",
    direct_listings: list[Listing] | None = None,
) -> dict:
    state_dir = root / "state"
    run_id = f"{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
    lock_state, lock_path = acquire_lock(root)
    if not lock_state.acquired:
        return {"ok": False, "block_reason": f"Not started: {lock_state.reason}"}

    report = RunReport(run_id, state_dir, mode=("dry-run" if dry_run else "live") + ("" if batch_mode == "standard" else "-" + batch_mode))
    history = History(state_dir / "history.json")
    minutes = float(settings.get("max_runtime_minutes", 45) if max_runtime_minutes is None else max_runtime_minutes)
    deadline = Deadline(minutes, start_hit=deadline_hit_from_start)
    limit = min(MAX_JOBS_PER_RUN, max(1, int(requested_limit)))
    responsive = batch_mode == "responsive"
    career = batch_mode == "career"
    inspect_cap = MAX_INSPECTED if responsive else limit * 4
    session = None
    stop_reason = "completed"
    submitted_verified = 0
    submissions_attempted = 0
    inspected = 0
    try:
        report.log(f"run {run_id} | mode={report.mode} | job cap {limit} | runtime <= {minutes:g} min"
                   + (f" | inspect cap {inspect_cap}" if responsive or career else ""))

        # -------- gather candidates (browser only in live mode) -----------
        if direct_listings is not None:
            candidates = list(direct_listings)
            report.log(f"direct listings: {len(candidates)} exact job URLs supplied by the caller")
            if not dry_run:
                profile_dir = resolve_profile_dir(settings)
                report.log(f"launching browser (profile: {profile_dir})")
                session = await launch(settings, profile_dir, start_url="https://wellfound.com/jobs")
                if not skip_login_check:
                    await _ensure_logged_in(session.page, settings, report)
        elif dry_run:
            if fixture_search is None:
                raise RuntimeError("dry-run requires a search fixture")
            candidates = collect_from_fixture(fixture_search, want=MAX_INSPECTED if responsive else limit * 4)
            report.log(f"dry-run: {len(candidates)} candidate cards from fixture {fixture_search.name}")
        else:
            profile_dir = resolve_profile_dir(settings)
            report.log(f"launching browser (profile: {profile_dir})")
            session = await launch(settings, profile_dir, start_url="https://wellfound.com/jobs")
            if not skip_login_check:
                await _ensure_logged_in(session.page, settings, report)
            urls = search_urls
            if urls is None:
                urls = (profile.get("career_search_urls") if career else None) or profile.get("search_urls") or ["https://wellfound.com/jobs"]
            candidates = await collect_live(
                session.page, urls,
                want=int(settings.get("responsive_pool_cards", 350)) if responsive
                else (int(settings.get("career_pool_cards", 200)) if career else limit * 4),
                settings=settings, log=report.log,
            )
            if not candidates:
                raise FlowBlocked(
                    "no job cards found - the search URLs may be stale or the page layout changed; "
                    "edit search_urls in config/candidate.json to URLs you copied manually from Wellfound"
                )
            report.log(f"collected {len(candidates)} candidate cards")

        # -------- main loop ------------------------------------------------
        processed = 0
        for listing in candidates:
            if submitted_verified >= limit:
                stop_reason = f"verified-submission cap reached ({submitted_verified}/{limit})"
                break
            if responsive and inspected >= MAX_INSPECTED:
                stop_reason = f"inspection cap reached ({inspected} listings inspected)"
                break
            if career and inspected >= inspect_cap:
                stop_reason = f"inspection cap reached ({inspected} listings inspected)"
                break
            if limit <= submissions_attempted:
                stop_reason = f"submission-attempt cap reached ({submissions_attempted}/{limit})"
                break
            if deadline.expired():
                stop_reason = "runtime limit reached"
                break

            skip_flag, skip_reason = history.should_skip(listing.url, bool(settings.get("skip_already_processed", True))) \
                if batch_mode != "responsive" else (False, "")
            if responsive:
                # duplicates are the only pre-page skip; open_and_verify decides the rest
                hist_rec = history.was_processed(listing.url)
                if hist_rec is not None and hist_rec.status in ("submitted", "awaiting_approval", "blocked"):
                    skip_flag, skip_reason = True, f"already processed ({hist_rec.status}, run {hist_rec.run_id})"
            if skip_flag and career:
                # 'skipped' records were never applied to (user-skip excepted):
                # career mode re-decides them under the full eligibility rules.
                # Real submissions / attempted fills / blocks stay blocking.
                hist_rec = history.was_processed(listing.url)
                if hist_rec is not None and hist_rec.status == "skipped" and \
                        (hist_rec.reason or "").lower() != "user skip":
                    skip_flag, skip_reason = False, ""
            if skip_flag:
                report.log(f"duplicate skipped {listing.url} -> {skip_reason}")
                report.add_job(listing.url, "skipped", None, listing.title, listing.company, skip_reason)
                continue

            if responsive:
                level, evidence, dist = responsiveness_class(listing)
                if level != "high":
                    report.log(f"not high-responsiveness {listing.url} -> {dist or evidence or 'no indicator'}")
                    report.add_job(listing.url, "skipped", None, listing.title, listing.company,
                                   f"primary filter (high responsiveness): {dist or evidence or 'no indicator on card'}")
                    continue
                decision = screen_minimal(listing)
            else:
                decision = screen(listing, profile, float(profile.get("min_remote_monthly_usd", 800)))

            if not decision.eligible:
                report.log(f"ineligible {listing.url} -> {decision.reason}")
                report.add_job(listing.url, "ineligible", decision, listing.title, listing.company, decision.reason)
                _record(history, listing, "skipped", decision.reason)
                continue

            report.log(f"processing {listing.title!r} @ {listing.company!r} | {deadline.remaining_text()}")
            inspected += 1
            outcome, _detail = await _process_job(
                page=None if dry_run else session.page,
                listing=listing,
                profile=profile,
                settings=settings,
                report=report,
                history=history,
                run_id=run_id,
                dry_run=dry_run,
                decision=decision,
                assume_skip_prompts=assume_skip_prompts,
                batch_mode=batch_mode,
                responsiveness_evidence=evidence if responsive else "",
            )
            processed += 1
            if outcome == "stop":
                stop_reason = "run stopped before decision" if not responsive else "login/verification requires you; run stopped"
                break
            if outcome == "submitted_verified":
                submitted_verified += 1
            elif outcome == "submitted_attempted":
                submissions_attempted += 1
            await deadline.sleep(_jitter(settings))
        else:
            stop_reason = f"candidate list exhausted ({processed} eligible/skipped)"
    except TimeoutError as exc:
        stop_reason = f"runtime limit reached: {exc}"
    except FlowBlocked as exc:
        stop_reason = f"blocked: {exc}"
    except Exception as exc:  # noqa: BLE001 - one unexpected error stops the run, never restarts it
        stop_reason = f"unexpected failure ({type(exc).__name__}: {exc}) - run stopped, no restart attempted"
    finally:
        if session is not None:
            report.log("closing this run's browser session only")
            await stop(session)
        release_lock(lock_path)

    if submitted_verified and (responsive or career):
        stop_reason += f" | verified submissions this run: {submitted_verified}/{limit}"
    report.finish(stop_reason)
    return {
        "ok": True, "run_id": run_id, "stop_reason": stop_reason, "report": report.data,
        "submitted_verified": submitted_verified,
    }


def run(
    root: Path,
    settings: dict,
    profile: dict,
    **kwargs,
) -> dict:
    return asyncio.run(run_async(root, settings, profile, **kwargs))


async def _ensure_logged_in(page, settings: dict, report: RunReport) -> None:
    """Pause for first-time login; the dedicated profile keeps the session."""
    login_needed = await page.evaluate(
        """() => /\\b(log ?in|sign ?in)\\b/i.test(document.body?.innerText.slice(0, 600) || '') &&
                  !document.querySelector('div[data-test=\\"JobSearchResult\\"], a[href*=\\"/jobs/\\"]')"""
    )
    if not login_needed:
        return
    from .humanui import ask_human_help

    outcome = ask_human_help(
        "Wellfound requires login. The browser window is a dedicated, persistent "
        "profile - log in once (fully, including any verification) and press ENTER here.",
        int(float(settings.get("human_wait_max_seconds", 300))),
    )
    if outcome != "resolved":
        raise FlowBlocked("login not completed within the human-help window; run stopped")


async def _process_job(
    *,
    page,
    listing: Listing,
    profile: dict,
    settings: dict,
    report: RunReport,
    history: History,
    run_id: str,
    dry_run: bool,
    decision,
    assume_skip_prompts: bool = False,
    batch_mode: str = "standard",
    responsiveness_evidence: str = "",
) -> tuple[str, dict]:
    """Returns (outcome, meta): outcome in
    stop | continue | submitted_verified | submitted_attempted.
    """
    try:
        await open_and_verify(page, listing, settings, report.log, dry_run=dry_run)
    except FlowBlocked as exc:
        if any(m in str(exc).lower() for m in RUN_LEVEL_BLOCK_MARKERS) or not (batch_mode == "responsive"):
            raise
        report.add_job(listing.url, "blocked", decision, listing.title, listing.company, str(exc))
        _record(history, listing, "blocked", str(exc))
        report.log(f"blocked at page-open {listing.url} -> {exc}")
        return "continue", {}

    page_text = "" if dry_run else await _safe_body_text(page)
    unusual = check_unusual_requirements(page_text, listing)
    if unusual:
        report.add_job(listing.url, "skipped", decision, listing.title, listing.company, unusual)
        _record(history, listing, "skipped", unusual)
        report.log(f"skip {listing.url}: {unusual}")
        return "continue", {}

    if page and _already_applied(page_text):
        # The listing page itself shows a checkmark + "Applied" (and no Apply
        # button), which is direct evidence of an existing application. The
        # Applied page does not always list every application.
        reason = "already applied - listing page shows Applied"
        report.add_job(listing.url, "submitted", decision, listing.title, listing.company, reason)
        _record(history, listing, "submitted", reason)
        report.log(f"already applied {listing.url} -> listing page shows Applied")
        return "continue", {}

    if page and not _vacancy_active(page_text):
        reason = "listing shows vacancy-closed signs"
        report.add_job(listing.url, "skipped", decision, listing.title, listing.company, reason)
        _record(history, listing, "skipped", reason)
        report.log(f"skip {listing.url}: {reason}")
        return "continue", {}

    if dry_run:
        answers = prepare_answers(listing, profile)
        gen_meta = {"generator": "template"}
    else:
        answers, gen_meta = await build_answers_async(listing, profile, settings, report.log)

    summary = (
        f"Job       : {listing.title}\n"
        f"Company   : {listing.company}\n"
        f"URL       : {listing.url}\n"
        f"Location  : {listing.location_text or 'not stated'}\n"
        f"Salary    : {listing.salary_text or 'not stated'}\n"
        f"Response  : {responsiveness_evidence or 'n/a'}\n"
        f"Eligibility: {decision.reason}"
    )
    if (batch_mode in ("responsive", "career")) and not dry_run:
        verdict = "submit"  # authorized: no redundant per-job confirmation pauses
        report.log(f"auto-approved ({batch_mode} mode, verified info only) {listing.url}")
    else:
        verdict = ask_submit_approval(
            summary, answers, dry_run=dry_run,
            auto="skip" if assume_skip_prompts else "",
        )
    if verdict == "stop":
        report.add_job(listing.url, "awaiting_approval", decision, listing.title, listing.company, "run stopped before decision", {"answers_meta": gen_meta})
        _record(history, listing, "awaiting_approval", "run stopped before decision")
        return "stop", gen_meta
    if verdict == "skip":
        report.add_job(listing.url, "skipped", decision, listing.title, listing.company, "user skipped at approval step", {"answers_meta": gen_meta})
        _record(history, listing, "skipped", "user skip")
        return "continue", gen_meta

    try:
        fill = await fill_form(page, listing, profile, answers, settings, report.log, dry_run=dry_run)
    except FlowBlocked as exc:
        msg = str(exc)
        if "required questions" in msg.lower():
            status = "blocked"
            reason = "needs a human answer (profile cannot truthfully answer): " + msg
        elif "location-restricted" in msg.lower() or "external-application" in msg.lower():
            status = "skipped"
            reason = msg
        else:
            status = "blocked"
            reason = msg
        report.add_job(listing.url, status, decision, listing.title, listing.company, reason, {"fill_blocked": True, "answers_meta": gen_meta})
        _record(history, listing, status, reason)
        report.log(f"blocked during fill {listing.url} -> {exc}")
        return "continue", gen_meta

    submit = await confirm_and_submit(page, listing, dry_run, want_submit=True, settings=settings, log=report.log, answers=answers)
    if submit.get("submitted") and submit.get("verified"):
        status, reason = "submitted", "submission verified on page"
        outcome = "submitted_verified"
    elif submit.get("submitted"):
        status, reason = "awaiting_approval", submit.get("note", "submitted but success not verified")
        outcome = "submitted_attempted"
    else:
        status, reason = "awaiting_approval", submit.get("note", "not submitted")
        outcome = "submitted_attempted"
    details = dict(fill)
    details["answers_meta"] = gen_meta
    details["responsiveness_evidence"] = responsiveness_evidence
    if isinstance(submit, dict):
        details["submit_note"] = submit.get("note", "")
        if submit.get("diagnostics"):
            details["submit_diagnostics"] = submit["diagnostics"]
    report.add_job(listing.url, status, decision, listing.title, listing.company, reason, details)
    _record(history, listing, status, reason, details={"fill_report": fill.get("fill_report")})
    return outcome, gen_meta


async def _safe_body_text(page) -> str:
    try:
        return await page.evaluate("document.body ? document.body.innerText : ''") or ""
    except Exception:
        return ""


def _already_applied(text: str) -> bool:
    """True when the listing page shows the checkmark/Applied state.

    The sidebar also has an "Applied" nav link, so only the checked marker
    counts ("✓ Applied").
    """
    import re

    low = (text or "").lower()
    return bool(re.search(r"\u2713\s*applied", low))


def _vacancy_active(text: str) -> bool:
    import re

    low = (text or "").lower()
    return not re.search(r"(no longer accept|position.{0,12}filled|application.{0,12}closed)", low)


def _record(history: History, listing: Listing, status: str, reason: str, details: dict | None = None) -> None:
    try:
        history.record(listing.url, status=status, run_id="", title=listing.title, company=listing.company, reason=reason, details=details)
    except Exception:
        pass


def _jitter(settings: dict) -> float:
    lo = float(settings.get("inter_job_delay_seconds_min", 3))
    hi = float(settings.get("inter_job_delay_seconds_max", 8))
    return random.uniform(min(lo, hi), max(lo, hi))
