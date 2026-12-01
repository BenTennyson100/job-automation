#!/usr/bin/env python3
"""Wellfound job-search & application agent - MANUAL launcher.

Run one of:
  python run_wellfound.py search           STRICTLY READ-ONLY: collect + screen listings
  python run_wellfound.py dry-run          offline test on saved fixtures
  python run_wellfound.py run              live run (asks approval per job)
  python run_wellfound.py login            open browser, complete login, exit
  python run_wellfound.py status           summary of processed history
  python run_wellfound.py clear-history    wipe duplicate-tracking history

This file is the ONLY supported entry point. Nothing here installs a Windows
scheduled task, service, watcher or gateway, and the workflow is never
launched automatically.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from wf_agent import runner  # noqa: E402
from wf_agent.lock import selftest as lock_selftest  # noqa: E402

CONFIG_DIR = ROOT / "config"
MAX_HARD_LIMIT = runner.MAX_JOBS_PER_RUN


def load_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        sys.exit(f"missing {path}; check out the config/ directory")
    except json.JSONDecodeError as exc:
        sys.exit(f"{path} is not valid JSON: {exc}")


def main(argv: list[str] | None = None) -> int:
    # Windows consoles default to a legacy code page (cp1252); job pages contain
    # characters like the rupee sign. Never let a print crash a run again.
    import sys as _sys

    for _stream in (_sys.stdout, _sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_run = sub.add_parser("run", help="live run against wellfound.com (asks approval per application)")
    p_run.add_argument("--limit", type=int, default=5, help=f"jobs this run, 1..{MAX_HARD_LIMIT} (default 5)")
    p_run.add_argument("--max-runtime", type=float, default=None, help="override max runtime in minutes")
    p_run.add_argument("--search-url", action="append", default=None, help="override search URL(s); repeatable")
    p_run.add_argument("--responsive", action="store_true", help="responsive batch mode: Wellfound responsiveness indicator as the only selection filter, auto-approval of ordinary verified applications, <=20 listings inspected, stops at the verified-submission cap")
    p_run.add_argument("--career", action="store_true", help="career batch mode: resume-relevance screening (full screen() rules) + auto-approval, uses career_search_urls from the profile")
    p_run.add_argument("--template-pitch", action="store_true", help="skip LLM pitch generation and use the deterministic template (fast, verified-info only)")

    p_dry = sub.add_parser("dry-run", help="offline test on saved fixture listings")
    p_dry.add_argument("--limit", type=int, default=MAX_HARD_LIMIT)
    p_dry.add_argument("--assume-no", action="store_true", help="auto-skip each approval prompt (non-interactive)")

    p_search = sub.add_parser("search", help="STRICTLY READ-ONLY search: collect + screen listings, no applications")
    p_search.add_argument("--limit", type=int, default=MAX_HARD_LIMIT, help=f"listings processed this run, 1..{MAX_HARD_LIMIT} (ceiling 5)")
    p_search.add_argument("--max-runtime", type=float, default=None, help="override max runtime in minutes")
    p_search.add_argument("--search-url", action="append", default=None, help="override search URL(s); repeatable")
    p_search.add_argument("--dry-run", action="store_true", help="offline test on saved fixture listings")
    p_search.add_argument("--no-detail-pages", action="store_true", help="skip individual listing pages (search page info only)")

    p_login = sub.add_parser("login", help="open persistent browser to finish Wellfound login once")
    sub.add_parser("status", help="show processed-job history summary")
    sub.add_parser("clear-history", help="delete duplicate-tracking history")
    sub.add_parser("selftest", help="validate the single-instance lock")

    args = parser.parse_args(argv)
    settings = load_json(CONFIG_DIR / "settings.json")
    profile = load_json(CONFIG_DIR / "candidate.json")

    if args.cmd == "dry-run":
        limit = min(MAX_HARD_LIMIT, max(1, args.limit))
        result = runner.run(
            ROOT, settings, profile,
            dry_run=True,
            requested_limit=limit,
            fixture_search=ROOT / "fixtures" / "sample_search.html",
            assume_skip_prompts=args.assume_no,
        )
        return 0 if result.get("ok") else 1

    if args.cmd == "run":
        limit = min(MAX_HARD_LIMIT, max(1, args.limit))
        if args.limit > MAX_HARD_LIMIT:
            print(f"note: --limit raised above {MAX_HARD_LIMIT}; the hard ceiling of {MAX_HARD_LIMIT} applies")
        if args.responsive and args.career:
            print("--responsive and --career are mutually exclusive", flush=True)
            return 2
        batch_mode = "responsive" if args.responsive else ("career" if args.career else "standard")
        if args.template_pitch:
            settings = dict(settings, message_generation="template")
        result = runner.run(
            ROOT, settings, profile,
            dry_run=False,
            requested_limit=limit,
            max_runtime_minutes=args.max_runtime,
            search_urls=args.search_url,
            batch_mode=batch_mode,
        )
        return 0 if result.get("ok") else 1

    if args.cmd == "search":
        from wf_agent.search_run import run_search

        limit = min(MAX_HARD_LIMIT, max(1, args.limit))
        result = run_search(
            ROOT, settings, profile,
            dry_run=args.dry_run,
            requested_limit=limit,
            max_runtime_minutes=args.max_runtime,
            search_urls=args.search_url,
            skip_detail_pages=args.no_detail_pages,
            fixture_search=ROOT / "fixtures" / "sample_search.html" if args.dry_run else None,
        )
        return 0 if result.get("ok") else 1

    if args.cmd == "login":
        return login_flow(settings)

    if args.cmd == "status":
        return show_status()

    if args.cmd == "clear-history":
        p = ROOT / "state" / "history.json"
        p.unlink(missing_ok=True)
        print(f"cleared {p}")
        return 0

    if args.cmd == "selftest":
        return lock_selftest()

    return 2


def login_flow(settings: dict, keep_minutes: float = 30) -> int:
    """One-time (or refresher) login in the dedicated persistent profile.

    The browser stays open until you close its window (or for keep_minutes).
    This deliberately does NOT depend on stdin: it must work even when this
    command is started from a detached console or a terminal without stdin -
    the browser window itself is the human interface.
    """
    import asyncio

    from wf_agent.browser import launch, resolve_profile_dir, stop

    profile_dir = resolve_profile_dir(settings)

    async def go() -> int:
        session = await launch(settings, profile_dir, start_url="https://wellfound.com")
        closed = asyncio.get_event_loop().create_future()

        def _on_closed() -> None:
            if not closed.done():
                closed.set_result("closed-by-user")

        session.context.once("close", _on_closed)
        try:
            print(
                f"Agent browser open (dedicated profile: {session.profile_dir}).\n"
                "Log in to Wellfound in that window. It stays open for up to "
                f"{int(keep_minutes)} min or until you close it; your session is then "
                "saved inside this isolated profile.",
                flush=True,
            )
            await asyncio.wait_for(closed, timeout=keep_minutes * 60)
            outcome = "resolved"
        except asyncio.TimeoutError:
            outcome = "timeout"
        try:
            if outcome == "resolved":
                print("browser closed by you; session kept on disk", flush=True)
            else:
                print(f"login window open-time limit ({int(keep_minutes)} min) reached; try again later", flush=True)
            return 0 if outcome == "resolved" else 1
        finally:
            await stop(session)

    return asyncio.run(go())

    return asyncio.run(go())


def show_status() -> int:
    path = ROOT / "state" / "history.json"
    if not path.exists():
        print("no history yet - the agent has not processed any listing")
        return 0
    records = json.loads(path.read_text(encoding="utf-8")).get("records", [])
    from collections import Counter

    counts = Counter(r["status"] for r in records)
    print(f"history: {len(records)} entries at {path}")
    for status, count in counts.most_common():
        print(f"  {status:<18} {count}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
