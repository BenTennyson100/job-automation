#!/usr/bin/env python3
"""Harvest the latest 'Ask HN: Who is hiring?' thread via the public Algolia API.

Each top-level comment is one opening posted by the company itself — the
application contact is published by the poster, so it is legitimate and
verifiable. Saves structured entries for the campaign pipeline.

Output: state/hn_harvest.json
"""
from __future__ import annotations

import html
import json
import re
import sys
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "state" / "hn_harvest.json"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0 Safari/537.36"
THREAD_ID = "49922569"  # fallback; resolved to the newest thread at runtime


def latest_thread_id() -> str:
    """Newest 'Ask HN: Who is hiring?' story, so the harvest is never stale."""
    data = fetch_json(
        "https://hn.algolia.com/api/v1/search_by_date"
        "?query=%22Ask%20HN%3A%20Who%20is%20hiring%3F%22&tags=story&hitsPerPage=20")
    best = None
    for hit in data.get("hits", []):
        title = (hit.get("title") or "").lower()
        if "who is hiring" not in title:
            continue
        if (hit.get("author") or "") != "whoishiring":
            continue
        if best is None or (hit.get("created_at") or "") > (best.get("created_at") or ""):
            best = hit
    return str(best.get("objectID")) if best else THREAD_ID

EMAIL_RE = re.compile(
    r"([A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})")
URL_RE = re.compile(r"https?://[^\s\)\"<>\\]+", re.I)
BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
HEADER_RE = re.compile(r"^#?\s*(.+?):")

EXCLUDE_TEXT = re.compile(
    r"\b(senior|\bsr\.?\b|staff|principal|architect|director|head of|vp of|\bvp\b)",
    re.I)


def fetch_json(url: str, timeout: float = 30.0):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def text_to(contact_list, txt: str) -> list[str]:
    found = []
    for email in EMAIL_RE.findall(txt):
        if email.lower().endswith(".jpg") or email.lower().endswith(".png"):
            continue
        if email in found:
            continue
        found.append(email)
    return found


def parse(comment_text: str) -> dict | None:
    raw = html.unescape(comment_text or "")
    # HN comments carry HTML; strip tags but keep line breaks
    raw = re.sub(r"<p>", "\n", raw)
    text = re.sub(r"<[^>]+>", "", raw).strip()
    if not text:
        return None
    emails = text_to([], text)
    urls = []
    for u in URL_RE.findall(text):
        u = u.rstrip(".,;")
        if "news.ycombinator.com" in u:
            continue
        if u not in urls:
            urls.append(u)
    # company: first bold in the original markdown-ish text after tag strip
    company = ""
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        header = HEADER_RE.match(line)
        cand = header.group(1) if header else line.split("|")[0].strip()
        cand = re.sub(r"^\d+[.)]\s*", "", cand).strip("* ").strip()
        if 2 <= len(cand) <= 60 and not cand.lower().startswith(("hi", "dear", "we are", "we're")):
            company = cand
        break
    return {
        "company": company,
        "emails": emails,
        "urls": urls[:4],
        "excerpt": text[:900],
    }


def walk(node, depth=0, acc=None):
    if acc is None:
        acc = []
    if node is None:
        return acc
    if depth == 1:
        acc.append(node)
    for child in node.get("children", []) or []:
        walk(child, depth + 1, acc)
    return acc


def main() -> int:
    global THREAD_ID
    THREAD_ID = latest_thread_id()
    root = fetch_json(f"https://hn.algolia.com/api/v1/items/{THREAD_ID}")
    # each child of the story is one opening comment
    top = root.get("children", []) or []
    print(f"thread: {root.get('title')} | top-level openings: {len(top)}")
    entries = []
    for node in top:
        rec = parse(node.get("text", ""))
        if not rec:
            continue
        rec["hn_id"] = node.get("id")
        rec["created"] = node.get("created_at")
        entries.append(rec)
    # keep fresher-plausible postings: drop seniority-tagged ones without entry cue
    fresh = [e for e in entries
             if ((e["emails"] or e["urls"])
                 and not EXCLUDE_TEXT.search(e["excerpt"]))]

    OUT.write_text(json.dumps({"thread": THREAD_ID, "entries": entries},
                              indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"{len(entries)} parsed entries -> {OUT}")
    with_contact = sum(1 for e in entries if e["emails"] or e["urls"])
    email_only = sum(1 for e in entries if e["emails"])
    print(f"with contact: {with_contact} | with email: {email_only} | fresher-safe with contact: {len(fresh)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
