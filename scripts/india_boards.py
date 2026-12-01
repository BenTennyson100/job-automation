#!/usr/bin/env python3
"""Harvest India-based companies' public ATS boards and screen them.

These are login-free public endpoints (Greenhouse board API, Lever postings
API, Ashby posting API). Every posting carries its description, so the shared
screener in wf_agent.screening can apply the same honest filters used for
Wellfound (seniority, country restriction, location, pay, role match).

Output: state/india_board_matches.json
"""
from __future__ import annotations

import json
import re
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from wf_agent.screening import Listing, screen  # noqa: E402

# Global AI/LLM companies whose boards are public and which hire remote from
# India often enough to be worth probing (verified to resolve 2026-11-19).
AI_BOARDS = {
    "cohere": ("Cohere", "ashby"),
    "composio": ("Composio", "ashby"),
    "deepgram": ("Deepgram", "ashby"),
    "dust": ("Dust", "ashby"),
    "elevenlabs": ("ElevenLabs", "ashby"),
    "gamma": ("Gamma", "ashby"),
    "gumloop": ("Gumloop", "ashby"),
    "langchain": ("LangChain", "ashby"),
    "linear": ("Linear", "ashby"),
    "livekit": ("LiveKit", "ashby"),
    "llamaindex": ("LlamaIndex", "ashby"),
    "lovable": ("Lovable", "ashby"),
    "modal": ("Modal", "ashby"),
    "n8n": ("n8n", "ashby"),
    "pinecone": ("Pinecone", "ashby"),
    "railway": ("Railway", "ashby"),
    "relevanceai": ("Relevance AI", "ashby"),
    "vapi": ("Vapi", "ashby"),
    "weaviate": ("Weaviate", "ashby"),
    "assemblyai": ("AssemblyAI", "greenhouse"),
    "vercel": ("Vercel", "greenhouse"),
}
UA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0 Safari/537.36",
    "Accept": "application/json",
}

# handle -> (company label, ats kind). Handles verified to resolve (2026-11-19).
BOARDS = {
    "druva": ("Druva", "greenhouse"),
    "glance": ("Glance", "greenhouse"),
    "groww": ("Groww", "greenhouse"),
    "observeai": ("Observe.AI", "greenhouse"),
    "slice": ("Slice", "greenhouse"),
    "cred": ("CRED", "lever"),
    "mindtickle": ("Mindtickle", "lever"),
    "rocketship": ("Rocketlane", "lever"),
    "zeta": ("Zeta", "lever"),
    "atlan": ("Atlan", "ashby"),
    "navi": ("Navi", "ashby"),
    "promise": ("Promise", "ashby"),
    "signoz": ("SigNoz", "ashby"),
    "tekion": ("Tekion", "ashby"),
    # Wider Indian-startup boards (unresolvable handles are skipped by the
    # fetcher, so a stale name costs one request and nothing else).
    "postman": ("Postman", "greenhouse"),
    "browserstack": ("BrowserStack", "greenhouse"),
    "freshworks": ("Freshworks", "greenhouse"),
    "chargebee": ("ChargeBee", "greenhouse"),
    "hasura": ("Hasura", "greenhouse"),
    "cleartax": ("ClearTax", "greenhouse"),
    "zomato": ("Zomato", "greenhouse"),
    "phonepe": ("PhonePe", "greenhouse"),
    "zepto": ("Zepto", "greenhouse"),
    "udaan": ("Udaan", "greenhouse"),
    "sharechat": ("ShareChat", "greenhouse"),
    "smallcase": ("smallcase", "greenhouse"),
    "upstox": ("Upstox", "greenhouse"),
    "purplle": ("Purplle", "greenhouse"),
    "inmobi": ("InMobi", "greenhouse"),
    "lenskart": ("Lenskart", "greenhouse"),
    "nykaa": ("Nykaa", "greenhouse"),
    "cultfit": ("Cult.fit", "greenhouse"),
    "whatfix": ("Whatfix", "lever"),
    "netomi": ("Netomi", "lever"),
    "invideo": ("InVideo", "lever"),
    "khatabook": ("Khatabook", "lever"),
    "ninjacart": ("Ninjacart", "lever"),
    "mfine": ("mfine", "lever"),
    "smallcase-lever": ("smallcase", "lever"),
    "skit": ("Skit.ai", "lever"),
    "leadsquared": ("LeadSquared", "lever"),
    "hackerrank": ("HackerRank", "lever"),
    "interviewbit": ("InterviewBit", "lever"),
    "scaler": ("Scaler", "lever"),
    "turing": ("Turing", "lever"),
    "deel": ("Deel", "ashby"),
    "remote": ("Remote", "ashby"),
    "sarvam": ("Sarvam AI", "ashby"),
    "mercor": ("Mercor", "ashby"),
    "unify": ("Unify", "ashby"),
    "fibr": ("Fibr", "ashby"),
    "brightmoney": ("BrightMoney", "ashby"),
    "zenda": ("Zenda", "ashby"),
    "m2p": ("M2P Fintech", "ashby"),
    "jupiter": ("Jupiter", "lever"),
    "fi": ("Fi Money", "lever"),
    "razorpay": ("Razorpay", "lever"),
    "meesho": ("Meesho", "lever"),
    "swiggy": ("Swiggy", "lever"),
    "groww-lever": ("Groww", "lever"),
    "urbancompany": ("Urban Company", "lever"),
    "delhivery": ("Delhivery", "lever"),
    "porter": ("Porter", "lever"),
    "darwinbox": ("Darwinbox", "lever"),
    "zoho": ("Zoho", "lever"),
}

GROUPS = {"india": BOARDS, "ai": AI_BOARDS}
DEFAULT_OUT = {"india": "india_board_matches.json", "ai": "ai_board_matches.json"}

TAG = re.compile(r"<[^>]+>")


def _get(url: str, timeout: float = 25.0):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def _text(html: str) -> str:
    return TAG.sub(" ", html or "").replace("&nbsp;", " ").replace("&amp;", "&")


def greenhouse(h: str, label: str) -> list[dict]:
    rows = _get(f"https://boards-api.greenhouse.io/v1/boards/{h}/jobs?content=true").get("jobs", [])
    out = []
    for p in rows:
        out.append({
            "ats": "greenhouse", "handle": h, "company": label,
            "job_id": str(p.get("id")), "title": p.get("title", ""),
            "location": (p.get("location") or {}).get("name", ""),
            "url": p.get("absolute_url", ""),
            "description": _text(p.get("content", ""))[:6000],
            "updated": p.get("updated_at", ""),
        })
    return out


def lever(h: str, label: str) -> list[dict]:
    out = []
    for p in _get(f"https://api.lever.co/v0/postings/{h}?mode=json"):
        cats = p.get("categories") or {}
        out.append({
            "ats": "lever", "handle": h, "company": label,
            "job_id": p.get("id", ""), "title": p.get("text", ""),
            "location": cats.get("location", ""),
            "workplace": cats.get("workplaceType", ""),
            "url": p.get("hostedUrl", ""),
            "description": (p.get("descriptionPlain") or _text(p.get("description", "")))[:6000],
            "updated": p.get("createdAt", ""),
        })
    return out


def ashby(h: str, label: str) -> list[dict]:
    data = _get(f"https://api.ashbyhq.com/posting-api/job-board/{h}?includeCompensation=true")
    out = []
    for p in (data.get("jobs") or []):
        comp = p.get("compensation") or {}
        summary = comp.get("compensationTierSummary") or ""
        out.append({
            "ats": "ashby", "handle": h, "company": label,
            "job_id": p.get("id", ""), "title": p.get("title", ""),
            "location": p.get("location", ""),
            "workplace": p.get("workplaceType", ""),
            "url": p.get("jobUrl", ""),
            "description": (p.get("descriptionPlain") or "")[:6000],
            "salary": summary,
            "updated": p.get("publishedAt", ""),
        })
    return out


def main() -> int:
    group = (sys.argv[1] if len(sys.argv) > 1 else "india").lower()
    boards = GROUPS.get(group)
    if boards is None:
        print(f"usage: {Path(__file__).name} [{'|'.join(GROUPS)}]")
        return 2
    out_path = ROOT / "state" / DEFAULT_OUT[group]
    profile = json.load(open(ROOT / "config" / "candidate.json", encoding="utf-8"))
    min_usd = float(profile.get("min_remote_monthly_usd") or 800)
    applied = set()
    for f in ("greenhouse_apply_results.json", "ashby_apply_results.json", "lever_apply_results.json"):
        p = ROOT / "state" / f
        if p.exists():
            for k, v in json.loads(p.read_text(encoding="utf-8")).items():
                if isinstance(v, dict) and v.get("ok"):
                    applied.add(str(v.get("job_id") or k))

    jobs: list[dict] = []
    errors = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        futs = {pool.submit({"greenhouse": greenhouse, "lever": lever, "ashby": ashby}[kind], h, label): (kind, h)
                for h, (label, kind) in boards.items()}
        for fut, (kind, h) in futs.items():
            try:
                rows = fut.result()
                print(f"OK   {kind}/{h}: {len(rows)} postings")
                jobs.extend(rows)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{kind}/{h}: {type(exc).__name__}: {str(exc)[:120]}")
                print(f"ERR  {kind}/{h}: {exc}")

    matches, rejected = [], []
    for j in jobs:
        listing = Listing(
            url=j["url"], title=j["title"], company=j["company"],
            location_text=j.get("location", "") or "",
            salary_text=j.get("salary", "") or "",
            description_excerpt=j.get("description", ""),
            extra={"work_type": j.get("workplace", "") or ""},
        )
        d = screen(listing, profile, min_usd)
        if d.eligible:
            j["why"] = d.reason
            matches.append(j)
        else:
            rejected.append({"company": j["company"], "title": j["title"], "reason": d.reason})

    for m in matches:
        m["already_applied"] = m["job_id"] in applied
    matches.sort(key=lambda m: (m["already_applied"], m["ats"], m["company"]))
    out_path.write_text(json.dumps({
        "scanned": len(jobs), "errors": errors,
        "matches": matches, "rejected_count": len(rejected),
    }, indent=1, ensure_ascii=False), encoding="utf-8")

    fresh = [m for m in matches if not m["already_applied"]]
    print(f"\n{len(jobs)} postings scanned -> {len(matches)} eligible ({len(fresh)} not yet applied)")
    for m in matches:
        flag = "APPLIED" if m["already_applied"] else "NEW    "
        print(f"{flag} {m['ats']:10} {m['company']:10} {m['title'][:52]:52} | {m['location'][:28]}")
    print(f"\nsaved {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
