"""Log the 34 round-4 email applications (sent 1 Dec 2026) to the tracker.

Reads state/email_apply_pending_round4.json (the exact to/subject/body per role)
plus the Gmail SENT message id captured for each send, appends CSV + workbook
rows, and records the companies in state/email_apply_final.json so future
shortlists never re-email them.

Idempotent: a (Company, Date, Platform) row already present is skipped.
"""
from __future__ import annotations

import csv
import json
from copy import copy
from pathlib import Path

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "state"
CSV_PATH = ROOT / "Job_Application_Tracker.csv"
XLSX_PATH = ROOT / "Job_Application_Tracker.xlsx"
PENDING = STATE / "email_apply_pending_round4.json"
FINAL = STATE / "email_apply_final.json"
LOG_MD = STATE / "email_apply_round4_sent.md"

DATE = "2026-12-01"
PLATFORM = "Email (HireDoor listing)"
TARGET = 300

# Gmail SENT message id for each successful send, keyed by company.
MSG_IDS = {
    "AHEAD": "1a2316a5b31fe20f",
    "AllEvents": "1a2316a5a361003d",
    "AskGalore": "1a2316a5b442946f",
    "DTC Group": "1a2316a5a3222b17",
    "Enerva Marine Solutions": "1a2316a5aba9c163",
    "Fast Code AI": "1a2316a5b057ae8a",
    "G - TECH Education (Adeona Technologies)": "1a2316a5a6f18a9a",
    "Playo": "1a2316a5a4ad6f5b",
    "Smartbox Ecommerce Solutions Pvt. Ltd.": "1a2316b618eb3d96",
    "TISSA Technology": "1a2316b5f23f70bf",
    "ClimaCrew": "1a2316b5eb38f030",
    "Exaktcode India": "1a2316b5f87faf61",
    "Feeding India (Zomato)": "1a2316b5e996cff0",
    "SparrowBytes FinTech Solutions": "1a2316b5f2cc9542",
    "Wits Innovation Lab": "1a2316b5fa2ac957",
    "Alpha Software": "1a2316b5e30dca7c",
    "Bear Systems": "1a2316c5aadc2a6a",
    "BigOpenCloud Inc": "1a2316c60f63e00f",
    "C5i": "1a2316c62c2a5ea0",
    "CODOCLY": "1a2316c5db63093a",
    "Data Couch": "1a2316c5d4a16c85",
    "Netlarx": "1a2316c5d7935504",
    "New Street Technologies": "1a2316c5f18863cd",
    "Prosperr.io": "1a2316c5d8c53ad0",
    "Blutec.AI + INSTA BIZ WEB": "1a2316d632515c78",
    "RedFerns Tech": "1a2316d616fab807",
    "VQcodes Software Solutions": "1a2316d5e75996bc",
    "CSG Technosol Private Limited": "1a2316d5f1554f22",
    "Dermatouch": "1a2316d609e8d37f",
    "F13 Technologies": "1a2316d603537fbe",
    "FNP": "1a2316d61c241934",
    "Mandelbulb Technologies": "1a2316d60de031a4",
    "General Mills": "1a2316dd36285a05",
    "THOUGHTS2BINARY": "1a2316dd293ec327",
}

emails = json.loads(PENDING.read_text(encoding="utf-8"))["emails"]
missing = [e["company"] for e in emails if e["company"] not in MSG_IDS]
assert not missing, f"no Gmail message id for: {missing}"

# ---------------------------------------------------------------- CSV
with open(CSV_PATH, encoding="utf-8-sig", newline="") as f:
    existing = list(csv.DictReader(f))

have = {(r["Company"].strip(), r["Date"], r["Platform"]) for r in existing}
last_id = max(
    (int(r["Application ID"].split("-")[1]) for r in existing
     if r["Application ID"].startswith("APP-")),
    default=0,
)

new_rows = []
nxt = last_id
for e in emails:
    if (e["company"].strip(), DATE, PLATFORM) in have:
        continue
    nxt += 1
    mid = MSG_IDS[e["company"]]
    new_rows.append({
        "Application ID": f"APP-{nxt:03d}",
        "Date": DATE,
        "Platform": PLATFORM,
        "Company": e["company"],
        "Role": e["role"],
        "Status": "Submitted - sent by email (Gmail SENT folder)",
        "Evidence": f"Gmail SENT message {mid} to {e['to']}; subject \"{e['subject']}\" "
                    f"(the listing's own required subject); resume attached; listing {e['url']}",
        "Job URL": e["url"],
        "Next action": "Follow up in 7 days if no reply",
    })

if new_rows:
    with open(CSV_PATH, "a", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(existing[0].keys()), lineterminator="\r\n")
        for r in new_rows:
            w.writerow(r)

# ---------------------------------------------------------------- XLSX
all_csv = list(csv.DictReader(open(CSV_PATH, encoding="utf-8-sig", newline="")))
for_sheet = [r for r in all_csv if r["Date"] == DATE and r["Platform"] == PLATFORM]
verified_total = sum(1 for r in all_csv if str(r.get("Status", "")).startswith("Submitted"))
platform_total = sum(1 for r in all_csv if r["Platform"] == PLATFORM)

wb = load_workbook(XLSX_PATH)
ws = wb["Applications"]
HEADER_ROW = 4
header = [c.value for c in ws[HEADER_ROW]]
cols = [header.index(k) + 1 for k in for_sheet[0].keys()] if for_sheet else []

existing_xl = {
    (str(ws.cell(row=r, column=4).value or "").strip(),
     str(ws.cell(row=r, column=2).value or ""),
     str(ws.cell(row=r, column=3).value or ""))
    for r in range(HEADER_ROW + 1, ws.max_row + 1)
}

template_row = ws.max_row
for r in for_sheet:
    if (r["Company"].strip(), r["Date"], r["Platform"]) in existing_xl:
        continue
    row = ws.max_row + 1
    for name, col in zip(r.keys(), cols):
        src = ws.cell(row=template_row, column=col)
        dst = ws.cell(row=row, column=col, value=r[name])
        dst._style = copy(src._style)
        dst.number_format = src.number_format
        dst.alignment = copy(src.alignment)

if for_sheet:
    ws.cell(row=1, column=1).value = f"Verified applications ({verified_total})"

s = wb["Summary"]
for row in s.iter_rows():
    label = row[0].value
    if label == "Verified applications":
        row[1].value = verified_total
    elif label == "Remaining to target":
        row[1].value = TARGET - verified_total
    elif label == PLATFORM and isinstance(row[1].value, int):
        row[1].value = platform_total

wb.save(XLSX_PATH)

# ---------------------------------------------------------------- ledger
final = json.loads(FINAL.read_text(encoding="utf-8"))
known = {(e.get("company") or "").strip().lower() for e in final["emails"]}
for e in emails:
    if e["company"].strip().lower() in known:
        continue
    final["emails"].append({"company": e["company"], "role": e["role"], "to": e["to"],
                            "subject": e["subject"], "url": e["url"]})
    known.add(e["company"].strip().lower())
final["count"] = len(final["emails"])
FINAL.write_text(json.dumps(final, indent=2, ensure_ascii=False), encoding="utf-8")

# ---------------------------------------------------------------- markdown
lines = [
    "# HireDoor round 4 - email applications sent (1 Dec 2026)",
    "",
    f"{len(emails)} roles, all confirmed email-apply in round 4 (technical-fit subset of the",
    "42 confirmed). Each was sent from ranjithsingh5424@gmail.com with",
    "Ranjith_Singh_Resume_2026.pdf attached, using the subject line the listing itself",
    "publishes in its \"How to apply\" mailto: link.",
    "",
    "| # | Company | Role | Email | Subject used | Gmail message | Listing |",
    "|---|---------|------|-------|--------------|---------------|---------|",
]
for i, e in enumerate(emails, 1):
    lines.append(
        f"| {i} | {e['company']} | {e['role']} | {e['to']} | {e['subject']} | "
        f"{MSG_IDS[e['company']]} | {e['url']} |"
    )
LOG_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")

print(f"CSV rows added: {len(new_rows)} | verified total now: {verified_total} | "
      f"remaining to 300: {TARGET - verified_total}")
print(f"first: {new_rows[0]['Application ID'] if new_rows else '-'} "
      f"last: {new_rows[-1]['Application ID'] if new_rows else '-'}")
print(f"email_apply_final.json now records {final['count']} emailed roles")
