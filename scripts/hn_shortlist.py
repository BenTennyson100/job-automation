#!/usr/bin/env python3
"""Shortlist the current 'Ask HN: Who is hiring?' thread for roles this
candidate can actually take: entry-level/fresher-friendly, India or
worldwide-remote, and technical.

Every comment in that thread is an opening posted by the company itself with
its own application contact, so an email to that address IS the application
channel - not cold outreach.

Output: state/hn_shortlist.json and state/hn_shortlist.csv
"""
from __future__ import annotations

import csv
import json
import re
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "state"
HARVEST = STATE / "hn_harvest.json"
OUT_JSON = STATE / "hn_shortlist.json"
OUT_CSV = STATE / "hn_shortlist.csv"

TECH = re.compile(
    r"\b(engineer|developer|software|backend|back-end|frontend|front-end|"
    r"full.?stack|python|data engineer|data analyst|machine learning|\bml\b|"
    r"\bai\b|llm|nlp|devops|sre|qa|test|platform|infrastructure|api)\b", re.I)
SENIOR = re.compile(
    r"\b(senior|staff|principal|lead|manager|director|head of|vp|architect|"
    r"[5-9]\+? years|10\+ years)\b", re.I)
ENTRY = re.compile(
    r"\b(intern|internship|junior|jr\.?|entry[- ]level|graduate|new grad|"
    r"fresher|trainee|associate|apprentice|0-2 years|1\+? years?)\b", re.I)
INTL = re.compile(
    r"(india|bengaluru|bangalore|hyderabad|pune|chennai|mumbai|noida|gurgaon|"
    r"worldwide|anywhere|global|remote|international|apac|asia)", re.I)
ONSITE_ELSEWHERE = re.compile(
    r"(onsite only|on-site only|in[- ]office only|must be in (?:the )?(?:us|usa|"
    r"united states|canada|uk|eu|europe)|us[- ]only|usa[- ]only|canada[- ]only)", re.I)


def main() -> int:
    data = json.loads(HARVEST.read_text(encoding="utf-8"))
    entries = data.get("entries", [])
    picked = []
    for e in entries:
        blob = "{} {}".format(e.get("company", ""), e.get("excerpt", ""))
        if not (e.get("emails") or e.get("urls")):
            continue
        if not TECH.search(blob):
            continue
        if SENIOR.search(blob[:400]) and not ENTRY.search(blob[:400]):
            continue
        if not INTL.search(blob):
            continue
        if ONSITE_ELSEWHERE.search(blob) and not re.search(r"india|worldwide|anywhere", blob, re.I):
            continue
        picked.append({
            "company": e.get("company", ""),
            "email": (e.get("emails") or [""])[0],
            "urls": e.get("urls", []),
            "hn_id": e.get("hn_id"),
            "created": e.get("created"),
            "excerpt": e.get("excerpt", ""),
        })

    OUT_JSON.write_text(json.dumps({"thread": data.get("thread"), "picked": picked},
                                   indent=2, ensure_ascii=False), encoding="utf-8")
    with OUT_CSV.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["company", "email", "apply_url", "hn_thread_comment", "excerpt"])
        for p in picked:
            w.writerow([p["company"], p["email"],
                        (p["urls"] or [""])[0],
                        f"https://news.ycombinator.com/item?id={p['hn_id']}",
                        p["excerpt"][:300].replace("\n", " ")])

    print(f"thread {data.get('thread')}: {len(entries)} entries -> {len(picked)} shortlisted")
    print(f"with email: {sum(1 for p in picked if p['email'])}")
    for p in picked[:25]:
        print(f"  {p['company'][:26]:<26} {p['email'][:34]:<34} {(p['urls'] or [''])[0][:48]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
