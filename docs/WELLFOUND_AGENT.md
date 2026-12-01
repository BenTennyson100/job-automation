# Wellfound Job Application Agent (safe, manual, single-instance)

A Python + Playwright rebuild of the old `wellfound-apply-5jobs` Hermes skill,
removing the exact mechanisms that caused the repeated Chrome launches.

## What changed vs. the old workflow (audit findings)

| Old behavior | Root cause | This build |
| --- | --- | --- |
| Chrome reopened repeatedly | Playwright pointed at the **live Chrome profile** (`User Data/Default`), which two processes cannot share; every launch failed and retried | Dedicated persistent profile in `%LOCALAPPDATA%\WellfoundAgent\browser-profile`; your normal Chrome is never touched |
| Runs triggered by themselves | The `Hermes_Gateway` scheduled task (runs at logon; 19 recorded starts) dispatched Hermes commands in the background | No scheduled task, service, watcher or gateway. The workflow is started **only** via `run_wellfound.py`, manually |
| Race between multiple Hermes commands | No single-instance control | File lock (`state/agent.lock`) with PID liveness check + stale-lock reclaim. Second launch refuses to start |
| Applications auto-submitted, "applied" claimed without verification | Old script clicked Submit and guessed success from text | Run **stops before submission**; per-job console approval (`y/n/q`); submission only after explicit approval; claimed success only when verified on-page |
| Unbounded loops / no time cap | 20 scroll rounds, infinite waits | Hard 5-job ceiling (enforced in code, not prompts), 45-min runtime deadline, bounded scrolls, bounded human-help waits |
| Duplicate applications possible | No history | `state/history.json` tracks every terminal outcome per listing URL; subsequent runs skip them |

## Commands (all manual)

```cmd
python run_wellfound.py selftest      :: verify the single-instance lock
python run_wellfound.py search        :: STRICTLY READ-ONLY: collect + screen listings, no applications
python run_wellfound.py dry-run       :: offline test against fixtures/sample_search.html
python run_wellfound.py login         :: one-time login in the dedicated browser profile
python run_wellfound.py run           :: live run, max 5 jobs, pauses for your approval per job
python run_wellfound.py status        :: what has been processed so far
python run_wellfound.py clear-history :: reset duplicate tracking
```

### Read-only search mode

`python run_wellfound.py search` (flags: `--limit 1..5`, `--max-runtime`, `--search-url`, `--dry-run`, `--no-detail-pages`)

Strictly read-only: verifies the session (no CAPTCHA workarounds), collects real listings from the configured
search URLs, visits each eligible listing page as ordinary navigation, extracts/salary/experience/signals,
screens against `config/candidate.json`, caps at 5 listings per run, skips anything already seen
(`state/search_seen.json` for search runs; blocking `state/history.json` is never written by search).
Output: per-run JSON in `state/runs/` plus readable `state/last_search_summary.txt`.
It contains no code path to Apply/submit forms (proven by tests: apply functions never exist in its imports,
and poisoned apply functions cannot be reached).

`run_wellfound.cmd dry-run` / `... run` does the same from Explorer, opening a console window that closes with the run.

## Live-run controls

- `--limit N` (1–5; values above 5 are **clamped to 5 in code**)
- `--max-runtime MIN` (default 45; every phase checks the deadline and stops cleanly)
- `--search-url URL` (repeatable) to override search pages; otherwise `search_urls` from `config/candidate.json`
- Per job the agent shows title / company / URL / location / salary / eligibility and the prepared pitch, then asks `y` (submit), `n` (skip), `q` (stop)
- CAPTCHA / login wall / verification: the run **pauses up to 5 minutes** (`human_wait_max_seconds` in config) for you to resolve it; expiry stops the run cleanly — no relaunch, no restart
- Paid applications, external forms (Typeform, GForms...) and vacancy-closed pages are auto-skipped with the reason logged
- Logs: `state/runs/<run_id>.json` per run + `state/history.json` (no credentials are ever written)

## Configuration (kept out of source)

- `config/candidate.json` — profile built **only from the real resume**; `years_experience_claimed` is deliberately `null` — never fabricate seniority. Edit freely.
- `config/settings.json` — run limits, timeouts, delay ranges, approval requirement
- `state/` — history, run logs (data, not code; safe to delete)

## Layout

```
run_wellfound.py     CLI entry point (manual only)
run_wellfound.cmd    double-click wrapper
wf_agent/            lock, history, screening, extract, search, apply_flow, runner, browser, humanui, reporting
config/              candidate.json, settings.json
fixtures/            sample_search.html for dry-runs
tests/               pytest suite (lock, cap, duplicates, screening, deadline, isolation)
```

## Known limitations

- Wellfound's search URLs are configured manually (`search_urls`); the agent verifies cards exist and stops with a clear message if none render.
- Compensations expressed as USD, or clearly convertible yearly USD amounts, are parsed; anything ambiguous is treated as "unspecified" per the rule (remote roles without a stated ≥ $800/month are skipped, never assumed).
- Only text fields (name/email/pitch textarea) are filled; extra custom questions on the modal are left for you in the paused state — review the browser window at the approval step.
- The pitch is template-composed from verified profile data (no AI provider keys, nothing invented).
