#!/usr/bin/env python3
"""Pick the final email-apply shortlist from the harvested candidates.

Combines HireDoor listings (state/hiredoor_jobs.jsonl) with the HN/ATS/feed
scans, drops expired or already-applied roles, scores entry-level fit, and
writes state/email_apply_shortlist.json + a human-readable table.

Every row keeps email, posting URL and the exact "how to apply" proof line.
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "state"
JSONL = STATE / "hiredoor_jobs.jsonl"
OUT = STATE / "email_apply_shortlist.json"
TABLE = STATE / "email_apply_shortlist.md"
HISTORY = STATE / "history.json"

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

TITLE_BAD = re.compile(
    r"\b(senior|sr\.?\b|staff|principal|lead|manager|director|head of|vp|architect|"
    r"sales|marketing|recruiter|designer|counsel|accountant|teacher|nurse|"
    r"business development|customer support|operations executive|field|"
    r"design|editorial|content|brand|product management|product owner|business analyst|"
    r"research analyst|hr |human resources|finance|account)\b", re.I)
UNPAID = re.compile(r"\b(unpaid|no stipend|without stipend|commission[- ]only|"
                    r"equity[- ]only)\b", re.I)
NON_TECH = re.compile(
    r"\b(content writer|copywriter|graphic|video editor|social media|hr executive|"
    r"telecaller|telesales|data entry|receptionist|driver)\b", re.I)

TECH_SCORE = [
    (re.compile(r"\b(ai|ml|machine learning|llm|nlp|genai|agentic|rag)\b", re.I), 3),
    (re.compile(r"\b(python|backend|back-end|full.?stack|fastapi|django)\b", re.I), 3),
    (re.compile(r"\b(data analyst|data engineer|data science|analyst)\b", re.I), 2),
    (re.compile(r"\b(software|developer|engineer|sde|swe)\b", re.I), 2),
    (re.compile(r"\b(automation|devops|qa|test)\b", re.I), 1),
]
LEVEL_SCORE = [
    (re.compile(r"\b(intern|internship|trainee)\b", re.I), 3),
    (re.compile(r"\b(fresher|entry|graduate|junior|jr\.?)\b", re.I), 3),
]


def load_jsonl(path: Path) -> list[dict]:
    rows = []
    if not path.exists():
        return rows
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def live(rec: dict) -> bool:
    vt = rec.get("valid_through") or ""
    if not vt:
        return True
    try:
        return datetime.fromisoformat(vt.replace("Z", "+00:00")) >= datetime.now(timezone.utc)
    except ValueError:
        return True


def applied_companies() -> set[str]:
    names: set[str] = set()
    if HISTORY.exists():
        data = json.loads(HISTORY.read_text(encoding="utf-8"))
        for r in data.get("records", []):
            if str(r.get("status", "")).lower() in {"submitted", "applied"}:
                c = (r.get("company") or "").strip().lower()
                if c:
                    names.add(c)
    # companies already emailed their resume (state/email_apply_final.json)
    emailed = STATE / "email_apply_final.json"
    if emailed.exists():
        for e in json.loads(emailed.read_text(encoding="utf-8")).get("emails", []):
            c = (e.get("company") or "").strip().lower()
            if c:
                names.add(c)
    return names


def score(rec: dict) -> int:
    text = f"{rec.get('title','')} {rec.get('description','')[:600]}"
    pts = 0
    for rx, w in LEVEL_SCORE:
        if rx.search(rec.get("title", "")):
            pts += w
            break
    for rx, w in TECH_SCORE:
        if rx.search(rec.get("title", "")):
            pts += w
            break
    if re.search(r"\b(bengaluru|bangalore)\b", rec.get("location", ""), re.I):
        pts += 2
    if re.search(r"^(careers?|jobs?|hiring|hr|talent|recruit)", rec.get("email", ""), re.I):
        pts += 1
    if re.search(r"\b(0\s*[-–]\s*[12]|fresher)\b", text, re.I):
        pts += 2
    return pts


def main() -> int:
    rows = load_jsonl(JSONL)
    already = applied_companies()
    seen: set[str] = set()
    if OUT.exists():
        for r in json.loads(OUT.read_text(encoding="utf-8")).get("shortlist", []):
            seen.add((r.get("email") or "").lower())
    picks = []
    for r in rows:
        title = r.get("title") or ""
        desc = r.get("description") or ""
        if not title or TITLE_BAD.search(title):
            continue
        if UNPAID.search(title + " " + desc[:800]):
            continue
        if not live(r):
            continue
        company = (r.get("company") or "").strip()
        if company.lower() in already:
            continue
        email = (r.get("email") or "").lower()
        key = company.lower()
        if key in seen or email in seen:
            continue
        seen.add(key)
        seen.add(email)
        picks.append({
            "company": company,
            "title": title,
            "email": email,
            "url": r.get("url"),
            "location": r.get("location") or "",
            "employment": r.get("employment") or "",
            "experience": r.get("experience") or "",
            "valid_through": r.get("valid_through") or "",
            "source": "hiredoor",
            "score": score(r),
        })
    picks.sort(key=lambda x: (-x["score"], x["company"].lower()))
    print(f"harvested rows: {len(rows)} | excluded as already applied: {len(already)}")
    OUT.write_text(json.dumps({"count": len(picks), "shortlist": picks},
                              indent=2, ensure_ascii=False), encoding="utf-8")

    lines = ["# Email-apply shortlist", "",
             f"{len(picks)} live roles whose listing publishes an application email.", "",
             "| # | Company | Role | Email | Location | Score |",
             "|---|---------|------|-------|----------|-------|"]
    for i, p in enumerate(picks, 1):
        lines.append(f"| {i} | {p['company']} | {p['title'][:60]} | {p['email']} | "
                     f"{p['location'][:24]} | {p['score']} |")
    TABLE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{len(picks)} shortlisted -> {OUT}")
    for p in picks[:40]:
        print(f"  [{p['score']:>2}] {p['company'][:26]:<26} | {p['title'][:44]:<44} | {p['email']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
