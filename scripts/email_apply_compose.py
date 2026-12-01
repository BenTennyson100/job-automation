#!/usr/bin/env python3
"""Compose per-role application emails for the shortlisted email-apply jobs.

Only verified resume facts (config/candidate.json) are used. One email per
company/role, naming that role and linking the listing, with the resume
attached at send time.

Output: state/email_apply_emails.json
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "state"
SHORTLIST = STATE / "email_apply_shortlist.json"
OUT = STATE / "email_apply_emails.json"

sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def subject_for(role: str) -> str:
    return f"Application - {role} - Ranjith Singh"


def body_for(role: str, company: str, url: str, location: str) -> str:
    where = f" ({location})" if location else ""
    return f"""Dear {company} Hiring Team,

I would like to apply for the {role} role{where} listed at {url}.

I am an early-career AI engineer based in Bangalore. I am currently an Applied AI Engineer Intern at Vidal Health, where I build automation for pharmacy preauthorization and claims adjudication that handles 10,000-20,000+ requests a week, including an OCR pipeline with ICD code-pair validation and a claims fraud-scoring model built on normalized risk features. Before that, as an AI Developer Intern at Spinabot (remote), I shipped ChatbotBuilder to production on Next.js, React and Convex with a RAG support pipeline and LLM-driven intent classification with confidence-threshold auto-resolution.

My working stack: Python, FastAPI, LangChain/LangGraph, CrewAI, tool calling and MCP, embeddings and vector databases, OCR pipelines, Pandas/OpenPyXL, AWS, MongoDB, Next.js/React, plus the OpenAI, Anthropic and Mistral APIs. I am completing a B.Tech in Computer Science (AI/ML) at Jain University, Bangalore.

My resume is attached. I am based in Bangalore and open to on-site, hybrid or remote work, and can join at short notice.

Best regards,
Ranjith Singh
+91-6300623020 | ranjithsingh5424@gmail.com
LinkedIn: https://linkedin.com/in/ranjith-singh-880408282
GitHub: https://github.com/Ranjithsingh2004
"""


def main() -> int:
    data = json.loads(SHORTLIST.read_text(encoding="utf-8"))
    rows = data.get("shortlist", [])
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    if limit:
        rows = rows[:limit]
    emails = []
    for r in rows:
        emails.append({
            "company": r["company"],
            "role": r["title"],
            "to": r["email"],
            "subject": subject_for(r["title"]),
            "body": body_for(r["title"], r["company"], r["url"], r["location"]),
            "url": r["url"],
            "score": r.get("score", 0),
        })
    OUT.write_text(json.dumps({"count": len(emails), "emails": emails},
                              indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"{len(emails)} emails composed -> {OUT}")
    for e in emails:
        print(f"  {e['company'][:28]:<28} | {e['role'][:40]:<40} | {e['to']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
