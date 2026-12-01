"""Log the 61 email applications sent on 1 Dec 2026 to the tracker.

Reads state/email_apply_pending_20261201.json (the exact prepared to/subject/
body per role) plus the Gmail SENT message id captured for each send, appends
CSV + workbook rows, and records the companies in state/email_apply_final.json
so future shortlists never re-email them.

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
PENDING = STATE / "email_apply_pending_20261201.json"
FINAL = STATE / "email_apply_final.json"
LOG_MD = STATE / "email_apply_sent_20261201.md"

DATE = "2026-12-01"
PLATFORM = "Email (HireDoor listing)"
TARGET = 300

# Gmail SENT message id for each successful send, keyed by company.
MSG_IDS = {
    "Friday Media Group": "1a2314d2094e4aeb",
    "Key Software Services Private Limited": "1a2314d212c753a7",
    "Nablon AI": "1a2314d21e96f997",
    "Revalsys Technologies": "1a2314d21f43ee10",
    "Snapdeal": "1a2314d20e3d29f9",
    "STAN": "1a2314d20e4778c9",
    "VDart Digital": "1a2314d2038360b7",
    "Codigo Mantra": "1a2314d20523f53e",
    "Mitigata": "1a2314df73c0bd3e",
    "RINNOVAR": "1a2314df60604745",
    "Ajark IT Solutions": "1a2314df87eb1466",
    "Allvest Securities Pvt. Ltd.": "1a2314df6b93722f",
    "Centrim Global": "1a2314df77d4677b",
    "Costonomy.ai": "1a2314df7b2d2edd",
    "Daloopa": "1a2314df7b423776",
    "Deccan AI": "1a2314df9783732d",
    "DnyanAI Consultancy & Solutions": "1a2314ec9868b665",
    "GeminiSoft": "1a2314ec8f4ce2e0",
    "IIT Kanpur": "1a2314ec93f8121d",
    "Intellina AI": "1a2314ec980c4082",
    "IRC Engineering Services (I) Pvt. Ltd.": "1a2314ec851cb1c0",
    "Karvo": "1a2314ec8e68e470",
    "Krystelis Ltd": "1a2314ec93020c3b",
    "Ninehawk": "1a2314ec8b788e3f",
    "PashuDhanQR": "1a2314f9b57a824c",
    "Provana": "1a2314f997b76553",
    "SimViz Labs": "1a2314f993e8cf02",
    "Stealth Startup": "1a2314f991d04f70",
    "Tndrr": "1a2314f9acdf0bad",
    "Vyloo": "1a2314f9826a733f",
    "AANSEACORE": "1a2314f99456e610",
    "ARDEM Incorporated": "1a2314f982db3f08",
    "Clinikally (YC S22)": "1a23150672982366",
    "Codknox": "1a231506798ce4db",
    "Exiliensoft Digital": "1a23150674cc304e",
    "Hyluminix Infosystems Private Limited": "1a23150669c69014",
    "InspironLabs": "1a231506610fb4ab",
    "Megamax Services": "1a2315067537af45",
    "Multiplyy": "1a23150656712c25",
    "Pixophilia": "1a231506727815ac",
    "TeroTAM Techlabs Pvt. Ltd": "1a2315140d2b578d",
    "Adiras Technologies Pvt. Ltd": "1a2315142c43847e",
    "Craon": "1a2315142908fbd8",
    "Freightmate": "1a2315141d71e156",
    "Karka AI & Tech Academy": "1a23151407c5e5f0",
    "Manufac Analytics": "1a231514078714db",
    "Real Time Data Services": "1a231514001dac6c",
    "Airtel": "1a2315141af39c7c",
    "AltOps": "1a23152110989045",
    "APEX TECHNO": "1a2315210ef707b6",
    "C-Zentrix": "1a23152112436d54",
    "CENTSTONE": "1a23152114b30efa",
    "Codilar Technologies": "1a231520fb449680",
    "Greateway Software": "1a23152115b85fd2",
    "PayU Finance": "1a231521020f32d6",
    "Kremlin Tech Ventures Private Limited": "1a2315211325f8ee",
    "Plasma Softech": "1a231529bdc2988b",
    "PNB MetLife India Insurance": "1a231529ff93910b",
    "ReferenceGlobe": "1a231529b45e455c",
    "SoftSensor.ai": "1a231529bdb4ebae",
    "Valuepitch": "1a231529b383a3c5",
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
verified_before = sum(1 for r in existing if str(r.get("Status", "")).startswith("Submitted"))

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
        "Evidence": f"Gmail SENT message {mid} to {e['to']}; subject \"{e['subject']}\"; "
                    f"resume attached; listing {e['url']}",
        "Job URL": e["url"],
        "Next action": "Follow up in 7 days if no reply",
    })

if new_rows:
    with open(CSV_PATH, "a", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(existing[0].keys()), lineterminator="\r\n")
        for r in new_rows:
            w.writerow(r)

# ---------------------------------------------------------------- XLSX
# Drive the sheet from the CSV so a re-run still repairs a sheet that lagged.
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

total = verified_total
if for_sheet:
    ws.cell(row=1, column=1).value = f"Verified applications ({total})"

s = wb["Summary"]
for row in s.iter_rows():
    label = row[0].value
    if label == "Verified applications":
        row[1].value = total
    elif label == "Remaining to target":
        row[1].value = TARGET - total
    elif label == PLATFORM and isinstance(row[1].value, int):
        row[1].value = platform_total

wb.save(XLSX_PATH)

# ---------------------------------------------------------------- already-emailed ledger
final = json.loads(FINAL.read_text(encoding="utf-8"))
known = {(e.get("company") or "").strip().lower() for e in final["emails"]}
for e in emails:
    if e["company"].strip().lower() in known:
        continue
    final["emails"].append(e)
    known.add(e["company"].strip().lower())
final["count"] = len(final["emails"])
FINAL.write_text(json.dumps(final, indent=2, ensure_ascii=False), encoding="utf-8")

# ---------------------------------------------------------------- markdown log
lines = [
    "# Email applications sent - 1 Dec 2026",
    "",
    f"{len(emails)} roles, all live HireDoor listings whose own \"How to apply\" instructs",
    "candidates to email a resume with a specific subject line. Each was sent from",
    "ranjithsingh5424@gmail.com with Ranjith_Singh_Resume_2026.pdf attached.",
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

print(f"CSV rows added: {len(for_sheet)} | verified total now: {total} | "
      f"remaining to 300: {TARGET - total}")
print(f"first: {for_sheet[0][chr(39)+chr(39)] if False else (new_rows[0][chr(65)+"pplication ID"] if new_rows else "-")} "
      f"last: {new_rows[-1]['Application ID'] if new_rows else '-'}")
print(f"email_apply_final.json now records {final['count']} emailed roles")
