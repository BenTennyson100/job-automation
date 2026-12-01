"""Append the 31 email applications (30 Nov 2026) to the tracker CSV + workbook.

Idempotent: rows already present (Platform 'Email (HireDoor listing)') are skipped.
"""
import csv
import json
from copy import copy
from pathlib import Path

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parent.parent
CSV_PATH = ROOT / "Job_Application_Tracker.csv"
XLSX_PATH = ROOT / "Job_Application_Tracker.xlsx"

DATE = "2026-11-30"
PLATFORM = "Email (HireDoor listing)"

# Gmail SENT message ids captured from the mailbox for each send.
MSG_IDS = {
    "Excellence Technologies": "1a22b9754c3cf3fd",
    "Dxora Technologies": "1a22b9754d19e6f3",
    "Glück Global Pvt Ltd": "1a22b975440d9a08",
    "Kansoft Solutions Pvt. Ltd.": "1a22b9754ad4e340",
    "Hanging Panda": "1a22b9756e161978",
    "NKB Playtech": "1a22b97540a0605b",
    "SOL9X": "1a22b9755546c8a4",
    "Algoaide Pvt. Ltd.": "1a22b97548b1c08d",
    "AtmousMind Technologies": "1a22b9849b0f3aea",
    "Shri Balaji Global": "1a22b98497188879",
    "Unique Digital Outreach Pvt. Ltd.": "1a22b98556deebc4",
    "Vianaar Homes": "1a22b9849cc9f134",
    "Achiredo Technologies": "1a22b98498b27811",
    "Ally Wiredsoft Solutions": "1a22b98491c3c082",
    "Architech Labs": "1a22b9849f78df9f",
    "Gain": "1a22b98487b93b0d",
    "Visnaix": "1a22b9947a33abcc",
    "Elephant in the Boardroom": "1a22b9947f461603",
    "ID Tech Solutions Pvt. Ltd.": "1a22b9944e970c57",
    "Neuralix AI": "1a22b9944440bc92",
    "ScriptBytes": "1a22b9945e6439d4",
    "Beroe": "1a22b99456458e2e",
    "Bravens Inc.": "1a22b994418e232d",
    "Envsoft Solutions LLP": "1a22b99459c24583",
    "Infotech.Works": "1a22b9a3e42e319c",
    "SEORCE": "1a22b9a3c288c612",
    "RYPP": "1a22b9a3d90e7116",
    "XL Advisors": "1a22b9a3ce83e6ca",
    "Zentrix Technologies": "1a22b9a41544c4f8",
    "AM Webtech Pvt. Ltd.": "1a22b9a3c71d16b4",
    "MatAll": "1a22b9a3ec7cd1df",
}

emails = json.load(open(ROOT / "state" / "email_apply_final.json", encoding="utf-8"))["emails"]
assert len(emails) == 31, len(emails)

# ---------------------------------------------------------------- CSV
with open(CSV_PATH, encoding="utf-8-sig", newline="") as f:
    existing = list(csv.DictReader(f))

have = {(r["Company"].strip(), r["Platform"]) for r in existing}
last_id = max(
    (int(r["Application ID"].split("-")[1]) for r in existing if r["Application ID"].startswith("APP-")),
    default=0,
)

new_rows = []
nxt = last_id
for e in emails:
    if (e["company"].strip(), PLATFORM) in have:
        continue
    nxt += 1
    mid = MSG_IDS[e["company"]]
    new_rows.append(
        {
            "Application ID": f"APP-{nxt:03d}",
            "Date": DATE,
            "Platform": PLATFORM,
            "Company": e["company"],
            "Role": e["role"],
            "Status": "Submitted - sent by email (Gmail SENT folder)",
            "Evidence": f"Gmail SENT message {mid} to {e['to']}; no bounce received as of 30 Nov",
            "Job URL": e["url"],
            "Next action": "Follow up in 7 days if no reply",
        }
    )

if new_rows:
    with open(CSV_PATH, "a", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(existing[0].keys()), lineterminator="\r\n")
        for r in new_rows:
            w.writerow(r)

# ---------------------------------------------------------------- XLSX
wb = load_workbook(XLSX_PATH)
ws = wb["Applications"]
HEADER_ROW = 4
header = [c.value for c in ws[HEADER_ROW]]
cols = [header.index(k) + 1 for k in new_rows[0].keys()] if new_rows else []

existing_xl = {
    (str(ws.cell(row=r, column=4).value or "").strip(), str(ws.cell(row=r, column=3).value or ""))
    for r in range(HEADER_ROW + 1, ws.max_row + 1)
}

template_row = ws.max_row
for r in new_rows:
    if (r["Company"].strip(), r["Platform"]) in existing_xl:
        continue
    row = ws.max_row + 1
    for name, col in zip(r.keys(), cols):
        src = ws.cell(row=template_row, column=col)
        dst = ws.cell(row=row, column=col, value=r[name])
        dst._style = copy(src._style)
        dst.number_format = src.number_format
        dst.alignment = copy(src.alignment)

if new_rows:
    ws.cell(row=1, column=1).value = f"Verified applications ({57 + len(new_rows)})"

# Summary sheet metrics + source line
s = wb["Summary"]
total = 57 + len(new_rows)
for row in s.iter_rows():
    label = row[0].value
    if label == "Verified applications":
        row[1].value = total
    elif label == "Remaining to target":
        row[1].value = 300 - total
    elif label == "Wellfound" and row[1].value == 57:
        # add the email channel as a second source row right below
        pass

# append email-channel source row after the Wellfound source row
for row in s.iter_rows():
    if row[0].value == "Wellfound" and row[1].value == 57:
        target = row[0].row
        s.insert_rows(target + 1)
        s.cell(row=target + 1, column=1, value=PLATFORM)
        s.cell(row=target + 1, column=2, value=len(new_rows))
        for col in range(1, 4):
            src = s.cell(row=target, column=col)
            dst = s.cell(row=target + 1, column=col)
            dst._style = copy(src._style)
            dst.alignment = copy(src.alignment)
        break

wb.save(XLSX_PATH)
print(f"CSV rows added: {len(new_rows)}  |  total verified now: {total}")
print("first:", new_rows[0]["Application ID"] if new_rows else "-", "last:", new_rows[-1]["Application ID"] if new_rows else "-")
