#!/usr/bin/env python3
"""Build the final application set: 28 email-apply roles, correct subjects.

Uses state/email_apply_enriched.json (each row carries the listing's own
"How to apply" instruction and any required subject line). Roles that are not
a fit for an AI/software/data early-career engineer are excluded.

Output: state/email_apply_final.json
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "state"
ENRICHED = STATE / "email_apply_enriched.json"
OUT = STATE / "email_apply_final.json"
BODY_FILE = ROOT / "config" / "email_body.txt"
NAME = "Ranjith Singh"

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# Companies to apply to (all technical, entry-level, email-apply confirmed).
PICK = [
    "Excellence Technologies",
    "Dxora Technologies",
    "Glück Global Pvt Ltd",
    "Kansoft Solutions Pvt. Ltd",
    "Hanging Panda",
    "NKB Playtech",
    "SOL9X",
    "Algoaide Pvt. Ltd.",
    "AtmousMind Technologies",
    "Shri Balaji Global",
    "Unique Digital Outreach Pvt Ltd",
    "Vianaar Homes",
    "Achiredo Technologies",
    "Ally Wiredsoft Solutions",
    "Architech Labs",
    "Gain",
    "Visnaix",
    "Elephant in the Boardroom",
    "ID Tech Solutions Pvt. Ltd",
    "Neuralix AI",
    "ScriptBytes",
    "Beroe",
    "Bravens Inc.",
    "Envsoft Solutions LLP",
    "Infotech.Works",
    "SEORCE",
    "RYPP",
    "XL Advisors",
    "Zentrix Technologies",
    "AM Webtech Pvt. Ltd.",
    "MatAll",
]

BODY = """Dear {company} Hiring Team,

I would like to apply for the {role} role{where} ({url}).

I am an early-career AI engineer based in Bangalore. I am currently an Applied AI Engineer Intern at Vidal Health, where I build automation for pharmacy preauthorization and claims adjudication handling 10,000-20,000+ requests a week, including an OCR pipeline with ICD code-pair validation and a claims fraud-scoring model built on normalized risk features. Before that, as an AI Developer Intern at Spinabot (remote), I shipped ChatbotBuilder to production on Next.js, React and Convex, with a RAG support pipeline and LLM-driven intent classification with confidence-threshold auto-resolution.

My working stack: Python, FastAPI, LangChain/LangGraph, CrewAI, tool calling and MCP, embeddings and vector databases, OCR pipelines, Pandas/OpenPyXL, AWS, MongoDB, Next.js/React, and the OpenAI, Anthropic and Mistral APIs. I am completing a B.Tech in Computer Science (AI/ML) at Jain University, Bangalore.

My resume is attached. I am based in Bangalore and open to on-site, hybrid or remote work, and can join at short notice.

Best regards,
Ranjith Singh
+91-6300623020 | ranjithsingh5424@gmail.com
LinkedIn: https://linkedin.com/in/ranjith-singh-880408282
GitHub: https://github.com/Ranjithsingh2004
"""


def body_template() -> str:
    """config/email_body.txt lets you send your own text; else the built-in one."""
    if BODY_FILE.exists():
        text = BODY_FILE.read_text(encoding="utf-8").strip()
        if text:
            return text + "\n"
    return BODY


def main() -> int:
    rows = json.loads(ENRICHED.read_text(encoding="utf-8"))["rows"]
    send_all = "--all" in sys.argv[1:]
    template = body_template()

    def norm(s: str) -> str:
        return "".join(ch for ch in s.lower() if ch.isalnum())

    by_company = {norm(r["company"]): r for r in rows}
    chosen, missing = [], []
    for name in ([] if send_all else PICK):
        key = norm(name)
        r = by_company.get(key)
        if r is None:
            for k, cand in by_company.items():
                if k.startswith(key) or key.startswith(k):
                    r = cand
                    break
        if r and r.get("email_channel"):
            chosen.append(r)
        else:
            missing.append(name)
    if send_all:
        chosen = [r for r in rows if r.get("email_channel")]

    emails = []
    for r in chosen:
        hint = (r.get("subject_hint") or "").strip()
        subject = ""
        if hint:
            subject = hint.replace("[Your Name]", NAME).replace("[your name]", NAME)
            # drop a leftover "- Your Name" placeholder (unbracketed form)
            subject = re.sub(r"[\s|–—-]*\byour name\b\s*$", "", subject, flags=re.I).strip()
            if subject.lower() in {"", "your name"}:
                subject = ""
        if not subject:
            subject = f"Application for {r['title']} - {NAME}"
        where = f", {r['location']}" if r.get("location") else ""
        emails.append({
            "company": r["company"],
            "role": r["title"],
            "to": r["email"],
            "subject": subject,
            "body": template.format(company=r["company"], role=r["title"],
                                    where=where, url=r["url"]),
            "url": r["url"],
            "instruction": r.get("instruction", ""),
        })

    OUT.write_text(json.dumps({"count": len(emails), "emails": emails},
                              indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"{len(emails)} applications prepared -> {OUT}")
    if missing:
        print("not matched:", ", ".join(missing))
    for i, e in enumerate(emails, 1):
        print(f"{i:>2}. {e['company'][:28]:<28} | {e['to']:<38} | {e['subject']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
