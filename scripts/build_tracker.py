#!/usr/bin/env python3
"""Build the multi-platform application tracker from what actually exists.

Nothing here is invented: every row comes from

  state/applied_page_audit.json   - applications confirmed on Wellfound's
                                    Applied page (read-only probe output)
  state/history.json              - one record per listing the agent touched
  state/india_board_matches.json  - screened matches from Indian ATS boards
  state/ai_board_matches.json     - screened matches from AI-company boards
  state/feed_matches.json         - screened matches from public remote feeds

Outputs (project root):

  Job_Application_Tracker.xlsx    - Summary / Applications / Queue / Needs you
                                    / Unverified
  Job_Application_Tracker.csv     - the Applications sheet as CSV
  tracker_queue.csv               - the Queue sheet as CSV
  state/tracker_summary.txt       - plain-text summary

Run: python scripts/build_tracker.py
"""
from __future__ import annotations

import csv
import json
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "state"
TODAY = date.today()

TARGET = 300


def load_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default
    except json.JSONDecodeError:
        return default


def norm_url(u: str) -> str:
    u = (u or "").strip()
    return u.split("?")[0].rstrip("/").lower()


HIST = (load_json(STATE / "history.json", {}) or {}).get("records", [])
AUDIT = load_json(STATE / "applied_page_audit.json", {}) or {}
INDIA = (load_json(STATE / "india_board_matches.json", {}) or {}).get("matches", [])
AI = (load_json(STATE / "ai_board_matches.json", {}) or {}).get("matches", [])
FEED = (load_json(STATE / "feed_matches.json", {}) or {}).get("matches", [])

# ---------------------------------------------------------------- applications
verified: dict[str, dict] = {}

for entry in AUDIT.get("confirmed", []):
    title, company, url = (list(entry) + ["", "", ""])[:3]
    verified[norm_url(url)] = {
        "platform": "Wellfound",
        "company": company or "",
        "title": title or "",
        "url": url,
        "status": "Submitted - confirmed on Applied page",
        "evidence": "Wellfound Applied page lists this job",
        "next": "Follow up in 5 days if no reply",
    }

for rec in HIST:
    if rec.get("status") == "submitted" and "already applied" in (rec.get("reason") or ""):
        u = norm_url(rec.get("url", ""))
        verified[u] = {
            "platform": "Wellfound",
            "company": rec.get("company", ""),
            "title": rec.get("title", ""),
            "url": rec.get("url", ""),
            "status": "Submitted - confirmed on the job page",
            "evidence": "Listing page shows the Applied checkmark",
            "next": "Follow up in 5 days if no reply",
        }

# ----------------------------------------------------- recorded but unverified
unverified: dict[str, dict] = {}
for rec in HIST:
    if rec.get("status") != "submitted":
        continue
    u = norm_url(rec.get("url", ""))
    if not u or u in verified:
        continue
    prev = unverified.get(u)
    ts = rec.get("timestamp", "")
    if prev and prev["date"] >= ts:
        continue
    unverified[u] = {
        "platform": "Wellfound",
        "company": rec.get("company", ""),
        "title": rec.get("title", ""),
        "url": rec.get("url", ""),
        "date": ts[:10],
        "note": (rec.get("reason") or "")[:160],
    }

# ----------------------------------------------------------------- queue
queue: dict[str, dict] = {}
for kind, rows, platform_default in (
    ("ats", INDIA, ""),
    ("ats", AI, ""),
    ("feed", FEED, ""),
):
    for m in rows:
        u = norm_url(m.get("url", ""))
        if not u or u in verified:
            continue
        if any(norm_url(r.get("url", "")) == u for r in HIST):
            continue
        if kind == "ats":
            ats = (m.get("ats") or "").title()
            platform = f"{ats} board" if ats else "Company ATS"
            how = (
                "Public ATS form (no login) - greenhouse/ashby apply scripts exist"
                if ats.lower() in ("greenhouse", "ashby")
                else "Public ATS form (no login) - Lever needs a form script"
            )
        else:
            platform = (m.get("source") or "feed").title()
            how = "Feed listing - open the link and apply on the company site"
        queue[u] = {
            "platform": platform,
            "company": m.get("company", ""),
            "title": m.get("title", ""),
            "location": m.get("location", ""),
            "url": m.get("url", ""),
            "how": how,
            "status": "Ready to apply",
        }

# --------------------------------------------------------------- needs you
needs: dict[str, dict] = {}
for rec in HIST:
    if rec.get("status") != "awaiting_approval":
        continue
    u = norm_url(rec.get("url", ""))
    if not u:
        continue
    prev = needs.get(u)
    if prev and prev["date"] >= rec.get("timestamp", ""):
        continue
    needs[u] = {
        "platform": "Wellfound",
        "company": rec.get("company", ""),
        "title": rec.get("title", ""),
        "url": rec.get("url", ""),
        "date": rec.get("timestamp", "")[:10],
        "blocker": (rec.get("reason") or "").replace("\n", " ")[:300],
    }

# ---------------------------------------------------------------- workbook
apps_cols = [
    ("Application ID", 16),
    ("Date", 12),
    ("Platform", 14),
    ("Company", 26),
    ("Role", 44),
    ("Status", 34),
    ("Evidence", 34),
    ("Job URL", 62),
    ("Next action", 30),
]
queue_cols = [
    ("Platform", 16),
    ("Company", 26),
    ("Role", 46),
    ("Location", 26),
    ("How to apply", 52),
    ("Status", 18),
    ("Job URL", 62),
]
need_cols = [
    ("Platform", 14),
    ("Company", 24),
    ("Role", 42),
    ("Blocked by", 70),
    ("Job URL", 58),
]
unv_cols = [
    ("Date", 12),
    ("Company", 24),
    ("Role", 44),
    ("Recorded note", 60),
    ("Job URL", 62),
]

HEAD_FILL = PatternFill("solid", fgColor="1F2937")
HEAD_FONT = Font(bold=True, color="FFFFFF")


def add_sheet(wb: Workbook, name: str, cols, rows, title: str, subtitle: str):
    ws = wb.create_sheet(name)
    ws["A1"] = title
    ws["A1"].font = Font(bold=True, size=14)
    ws["A2"] = subtitle
    ws["A2"].font = Font(italic=True, color="555555")
    header_row = 4
    for i, (label, width) in enumerate(cols, 1):
        c = ws.cell(row=header_row, column=i, value=label)
        c.fill = HEAD_FILL
        c.font = HEAD_FONT
        c.alignment = Alignment(vertical="center")
        ws.column_dimensions[get_column_letter(i)].width = width
    ws.freeze_panes = ws.cell(row=header_row + 1, column=1)
    for r, row in enumerate(rows, header_row + 1):
        for i, value in enumerate(row, 1):
            cell = ws.cell(row=r, column=i, value=value)
            cell.alignment = Alignment(vertical="top", wrap_text=i in (4, 5, 6, 7))
    if rows:
        ws.auto_filter.ref = (
            f"A{header_row}:{get_column_letter(len(cols))}{header_row + len(rows)}"
        )
    return ws


wb = Workbook()
wb.remove(wb.active)

# Summary
ws = wb.create_sheet("Summary")
ws.column_dimensions["A"].width = 52
ws.column_dimensions["B"].width = 18
ws.column_dimensions["C"].width = 70

ws["A1"] = "Job application tracker - every platform"
ws["A1"].font = Font(bold=True, size=16)
ws["A2"] = f"Generated {TODAY.isoformat()} from agent records. Only verified rows count as applications."
ws["A2"].font = Font(italic=True, color="555555")

counts = Counter()
for r in HIST:
    counts[r.get("status") or "?"] += 1

summary_rows = [
    ("Target", TARGET, "Applications the user asked for"),
    ("Verified applications", len(verified), "Wellfound Applied page, or the job page's Applied checkmark"),
    ("Recorded but unverified", len(unverified), "Submit was recorded once; the Applied page was never checked for these"),
    ("Ready-to-apply queue", len(queue), "Screened India-eligible entry-level roles from public boards/feeds"),
    ("Waiting on your answers", len(needs), "Forms that stop on facts only the candidate can supply"),
    ("Listings inspected (history)", len(HIST), "Every listing the agent opened and screened"),
    ("Remaining to target", max(0, TARGET - len(verified)), "Verified applications still needed"),
]

ws["A4"] = "Metric"
ws["B4"] = "Value"
ws["C4"] = "Meaning"
for c in ("A4", "B4", "C4"):
    ws[c].fill = HEAD_FILL
    ws[c].font = HEAD_FONT
row = 5
for label, value, meaning in summary_rows:
    ws.cell(row=row, column=1, value=label)
    v = ws.cell(row=row, column=2, value=value)
    if isinstance(value, int):
        v.font = Font(bold=True, size=12)
    ws.cell(row=row, column=3, value=meaning).alignment = Alignment(wrap_text=True)
    row += 1

row += 1
ws.cell(row=row, column=1, value="Where the applications came from").font = Font(bold=True, size=12)
row += 1
platform_counts = Counter(r["platform"] for r in verified.values())
for plat, n in platform_counts.most_common():
    ws.cell(row=row, column=1, value=plat)
    ws.cell(row=row, column=2, value=n)
    row += 1

row += 1
ws.cell(row=row, column=1, value="Honest throughput").font = Font(bold=True, size=12)
row += 1
rate = (len(verified) / len(HIST) * 100) if HIST else 0
for line in [
    f"{len(HIST):,} listings inspected produced {len(verified)} verified applications ({rate:.1f}%).",
    "Most listings fail screening: wrong seniority, non-India location, or pay below the floor.",
    f"At this rate {TARGET} verified applications needs roughly "
    f"{int(TARGET / max(rate, 0.01) * 100):,} more listings inspected.",
    "Wellfound is the only platform with an authenticated, automated apply path.",
    "ATS boards (Greenhouse/Ashby) can be applied to without login; LinkedIn/Naukri need your sign-in.",
]:
    ws.cell(row=row, column=1, value=line).alignment = Alignment(wrap_text=False)
    row += 1

# Applications
apps_rows = []
for i, rec in enumerate(
    sorted(verified.values(), key=lambda r: (r["platform"], r["company"], r["title"])), 1
):
    apps_rows.append(
        [
            f"APP-{i:03d}",
            TODAY.isoformat(),
            rec["platform"],
            rec["company"] or "(unlisted)",
            rec["title"],
            rec["status"],
            rec["evidence"],
            rec["url"],
            rec["next"],
        ]
    )
add_sheet(
    wb,
    "Applications",
    apps_cols,
    apps_rows,
    f"Verified applications ({len(apps_rows)})",
    "Each row is backed by the platform's own Applied state, not by a click log.",
)

# Queue
queue_rows = [
    [r["platform"], r["company"], r["title"], r["location"], r["how"], r["status"], r["url"]]
    for r in sorted(queue.values(), key=lambda r: (r["platform"], r["company"]))
]
add_sheet(
    wb,
    "Queue",
    queue_cols,
    queue_rows,
    f"Ready-to-apply queue ({len(queue_rows)})",
    "Screened against the resume rules: entry-level titles, India-eligible location, pay floor.",
)

# Needs you
need_rows = [
    [r["platform"], r["company"] or "(unlisted)", r["title"], r["blocker"], r["url"]]
    for r in sorted(needs.values(), key=lambda r: r["date"], reverse=True)
]
add_sheet(
    wb,
    "Needs you",
    need_cols,
    need_rows,
    f"Waiting on your answers ({len(need_rows)})",
    "The form rejected the submit because a required question has no verified answer.",
)

# Unverified
unv_rows = [
    [r["date"], r["company"] or "(unlisted)", r["title"], r["note"], r["url"]]
    for r in sorted(unverified.values(), key=lambda r: r["date"], reverse=True)
]
add_sheet(
    wb,
    "Unverified",
    unv_cols,
    unv_rows,
    f"Recorded but not confirmed ({len(unv_rows)})",
    "Kept visible on purpose: a recorded submit is not proof of an application.",
)

out_xlsx = ROOT / "Job_Application_Tracker.xlsx"
wb.save(out_xlsx)

# CSVs
def write_csv(path: Path, cols, rows):
    with path.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow([c for c, _ in cols])
        w.writerows(rows)


write_csv(ROOT / "Job_Application_Tracker.csv", apps_cols, apps_rows)
write_csv(ROOT / "tracker_queue.csv", queue_cols, queue_rows)

lines = [
    "JOB APPLICATION TRACKER",
    f"Generated: {datetime.now().isoformat(timespec='seconds')}",
    "",
    f"Target                                   : {TARGET}",
    f"Verified applications                    : {len(verified)}",
    f"Recorded but unverified                  : {len(unverified)}",
    f"Ready-to-apply queue (all platforms)     : {len(queue)}",
    f"Waiting on your answers                  : {len(needs)}",
    f"Listings inspected so far                : {len(HIST)}",
    f"Remaining to target                      : {max(0, TARGET - len(verified))}",
    "",
    "Verified by platform:",
]
for plat, n in platform_counts.most_common():
    lines.append(f"  {plat:<38}{n}")
lines += [
    "",
    "Queue by platform:",
]
for plat, n in Counter(r["platform"] for r in queue.values()).most_common():
    lines.append(f"  {plat:<38}{n}")
lines += [
    "",
    "Files:",
    "  Job_Application_Tracker.xlsx  (Summary, Applications, Queue, Needs you, Unverified)",
    "  Job_Application_Tracker.csv   (applications only)",
    "  tracker_queue.csv             (queue only)",
]
(STATE / "tracker_summary.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
print("\n".join(lines))
