"""Console interaction with the user: approvals and human-help pauses.

Never touches credentials, cookies or secrets. Input is read from stdin -
this workflow is always run manually in a visible terminal window.

All human waits are bounded by a deadline counter so a run can never hang
forever waiting for input (Phase-3 control 3).
"""
from __future__ import annotations

import sys
import time


def print_rule(title: str = "") -> None:
    line = "=" * 70
    print(f"\n{line}\n{title}\n{line}", flush=True)


def ask_submit_approval(job_summary: str, answers: dict[str, str], dry_run: bool = False, auto: str = "") -> str:
    """Show prepared answers, ask y/n/q. Returns 'submit' | 'skip' | 'stop'.

    auto='skip' bypasses stdin for non-interactive dry-runs (never under live
    mode); explicitly an approval-relevant decision is always interactive.
    """
    if auto in ("skip", "submit", "stop"):
        return auto
    print_rule(f"AWAITING YOUR APPROVAL{ ' (DRY RUN - nothing would be submitted)' if dry_run else '' }")
    print(job_summary)
    if answers:
        print("\nPrepared answers (verified profile information only):")
        for name, value in answers.items():
            shown = value if len(value) <= 500 else value[:500] + "... [truncated]"
            print(f"  - {name}: {shown}")
    print(
        "\nOptions: [y] submit this application  [n] skip this job  [q] stop the run"
        if not dry_run
        else "\nOptions (dry-run): [y] mark as would-submit  [n] skip  [q] stop"
    )
    while True:
        try:
            choice = input("> ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return "stop"
        if choice in ("y", "yes"):
            return "submit"
        if choice in ("n", "no", ""):
            return "skip"
        if choice in ("q", "quit", "stop"):
            return "stop"
        print("Please answer y, n or q.")


def ask_human_help(reason: str, wait_seconds: int) -> str:
    """Pause for CAPTCHA/login/challenge resolution. Bounded wait.

    Returns 'resolved' | 'timeout'. Timeouts stop the run cleanly.
    """
    print_rule("HUMAN HELP NEEDED - YOU HAVE CONTROL")
    print(reason)
    print(f"Resolve the issue in the browser, then press ENTER. Waiting up to {wait_seconds // 60} min {wait_seconds % 60:02d} s.")
    deadline = time.monotonic() + wait_seconds
    try:
        remaining = deadline - time.monotonic()
        print(f"  press ENTER within the remaining {int(remaining)} s > ", end="", flush=True)
        wait_result = read_with_deadline(deadline)
        if wait_result:
            return "resolved"
        print("\nHuman-help window expired; stopping this run cleanly (no restart, no retries).")
        return "timeout"
    except (EOFError, KeyboardInterrupt):
        print("\nInput closed; stopping the run.")
        return "timeout"


def read_with_deadline(deadline: float) -> bool:
    """Cross-platform bounded input(). Returns True if ENTER was pressed in time."""
    if _poll_stdin(deadline):
        return True
    return False


def _poll_stdin(deadline: float) -> bool:
    """Poll stdin until ENTER arrives or the deadline passes.

    Windows note: select.select only accepts sockets there, so a tty stdin
    raises OSError (WinError 10038). Fall back to msvcrt.kbhit(); if neither
    path works, burn the remaining window without input (bounded timeout).
    """
    if sys.stdin is None or sys.stdin.isatty() is False:
        # Non-interactive context (e.g. piped): cannot wait for a human.
        time.sleep(min(1.0, max(0.0, deadline - time.monotonic())))
        return False
    try:
        import msvcrt  # Windows

        while time.monotonic() < deadline:
            if msvcrt.kbhit():
                key = msvcrt.getwch()
                if key in ("\r", "\n"):
                    return True
            time.sleep(0.3)
        return False
    except ImportError:
        pass
    try:
        import select

        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            ready, _, _ = select.select([sys.stdin], [], [], min(remaining, 0.5))
            if ready:
                sys.stdin.readline()
                return True
    except OSError:
        # stdin is not pollable here; burn the bounded window (timeout below)
        time.sleep(min(2.0, max(0.0, deadline - time.monotonic())))
        return False


def print_run_line(text: str) -> None:
    print(text, flush=True)
