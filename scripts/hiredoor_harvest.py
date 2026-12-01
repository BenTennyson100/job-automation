#!/usr/bin/env python3
"""Harvest HireDoor (hiredoor.in) listings that accept applications by email.

HireDoor listings publish "How to apply: Mail to <company address>" with a real
mailto: to the employer, plus schema.org JobPosting JSON-LD (title, company,
location, dates, employment type). So an email to that address is the listed
application channel, and every record keeps its source URL as proof.

Output: state/hiredoor_jobs.jsonl  (append-only, resumable)
        state/hiredoor_candidates.json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "state"
JSONL = STATE / "hiredoor_jobs.jsonl"
OUT = STATE / "hiredoor_candidates.json"
SITEMAP = "https://hiredoor.in/sitemap-jobs.xml"

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"}

SLUG_OK = re.compile(
    r"(intern|internship|junior|fresher|trainee|graduate|entry|associate|"
    r"software-engineer|software-developer|developer|engineer|python|"
    r"ai|ml|machine-learning|data-analyst|data-engineer|data-science|"
    r"backend|back-end|full-stack|fullstack|frontend|llm|nlp|genai|"
    r"agentic|automation|devops|qa|analyst)", re.I)
SLUG_BAD = re.compile(
    r"(senior|sr-|lead|principal|manager|director|head-|vp-|architect|"
    r"sales|marketing|designer|recruiter|content-writer|counsel|"
    r"business-development|hr-|finance|accountant|operations|customer-support|"
    r"mechanical|electrical|civil|medical|pharma|nurse|teacher)", re.I)

MAILTO_RE = re.compile(r"mailto:([A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})")
LDJSON_RE = re.compile(r'<script type="application/ld\+json">(.*?)</script>', re.S)
TAG_RE = re.compile(r"<[^>]+>")

SKIP_EMAIL_DOMAINS = ("hiredoor.in",)


def fetch(url: str, timeout: float = 12.0, retries: int = 1) -> str:
    last: Exception | None = None
    for _ in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8", "replace")
        except Exception as exc:  # noqa: BLE001 - retry transient read timeouts
            last = exc
    raise last  # type: ignore[misc]


def sitemap_urls() -> list[str]:
    xml = fetch(SITEMAP, timeout=40)
    return re.findall(r"<loc>(.*?)</loc>", xml)


def job_posting(html: str) -> dict | None:
    for block in LDJSON_RE.findall(html):
        try:
            data = json.loads(block)
        except json.JSONDecodeError:
            continue
        items = data if isinstance(data, list) else [data]
        for it in items:
            if isinstance(it, dict) and it.get("@type") == "JobPosting":
                return it
    return None


def company_emails(html: str) -> list[str]:
    out = []
    for e in MAILTO_RE.findall(html):
        e = e.lower()
        if any(d in e for d in SKIP_EMAIL_DOMAINS):
            continue
        if e not in out:
            out.append(e)
    return out


def parse_page(url: str) -> dict | None:
    html = fetch(url)
    jp = job_posting(html)
    if not jp:
        return None
    org = (jp.get("hiringOrganization") or {}).get("name") or ""
    addr = ((jp.get("jobLocation") or {}).get("address") or {})
    loc = " ".join(x for x in [addr.get("addressLocality"), addr.get("addressRegion"),
                               addr.get("addressCountry")] if x)
    emails = company_emails(html)
    if not emails:
        return None
    desc = TAG_RE.sub(" ", jp.get("description") or "")
    desc = re.sub(r"\s+", " ", desc).strip()
    # experience chip, if the page prints one
    exp = ""
    m = re.search(r"(Fresher|0\s*[-–]\s*\d\s*(?:Years?|yrs)|1\s*[-–]\s*\d\s*(?:Years?|yrs)|"
                  r"\d+\+?\s*Years?)", html)
    if m:
        exp = m.group(1)
    return {
        "url": url,
        "title": jp.get("title") or "",
        "company": org,
        "location": loc,
        "employment": jp.get("employmentType") or "",
        "posted": jp.get("datePosted") or "",
        "valid_through": jp.get("validThrough") or "",
        "email": emails[0],
        "all_emails": emails,
        "experience": exp,
        "description": desc[:2000],
        "fetched": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def load_done() -> set[str]:
    if not JSONL.exists():
        return set()
    done = set()
    with JSONL.open(encoding="utf-8") as fh:
        for line in fh:
            try:
                done.add(json.loads(line)["url"])
            except Exception:  # noqa: BLE001
                continue
    return done


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="max pages to fetch this run")
    ap.add_argument("--workers", type=int, default=20)
    args = ap.parse_args()

    urls = [u for u in sitemap_urls() if SLUG_OK.search(u) and not SLUG_BAD.search(u)]
    done = load_done()
    todo = [u for u in urls if u not in done]
    if args.limit:
        todo = todo[: args.limit]
    print(f"sitemap: {len(urls)} matching slugs | already done: {len(done)} | this run: {len(todo)}")

    ok = miss = err = 0
    with JSONL.open("a", encoding="utf-8") as fh, ThreadPoolExecutor(args.workers) as pool:
        futs = {pool.submit(parse_page, u): u for u in todo}
        for i, fut in enumerate(as_completed(futs), 1):
            try:
                rec = fut.result()
            except Exception:  # noqa: BLE001
                err += 1
                continue
            if rec:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                ok += 1
            else:
                miss += 1
            if i % 25 == 0:
                fh.flush()
                print(f"  {i}/{len(todo)}  email-apply: {ok}  no-email: {miss}  errors: {err}")

    rows = []
    if JSONL.exists():
        for line in JSONL.read_text(encoding="utf-8").splitlines():
            try:
                rows.append(json.loads(line))
            except Exception:  # noqa: BLE001
                continue
    now = datetime.now(timezone.utc)
    live = []
    for r in rows:
        vt = r.get("valid_through") or ""
        try:
            if vt and datetime.fromisoformat(vt.replace("Z", "+00:00")) < now:
                continue
        except ValueError:
            pass
        live.append(r)
    OUT.write_text(json.dumps({"count": len(live), "jobs": live},
                              indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\n{ok} new email-apply listings this run | {len(live)} total unexpired -> {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
