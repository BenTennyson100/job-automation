"""Log inbound responses to the 61 email applications sent on 1 Dec 2026.

Checked Gmail on 2026-12-01 ~11:30 UTC:
  * from:<all 61 recipient addresses> after:2026/12/01  -> 1 hit (Airtel OOO)
  * mailer-daemon / postmaster / delivery-failure searches -> 0 hits
  * subject-level auto-reply and bounce-keyword searches   -> same 1 hit, 0 bounces

So: 1 auto-reply, 0 bounces, 0 substantive replies. The Airtel row keeps its
"Submitted - ..." prefix so the verified-application counts stay correct.
Idempotent: re-running does not duplicate the evidence text.
"""
from __future__ import annotations

import csv
from copy import copy
from pathlib import Path

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parent.parent
CSV_PATH = ROOT / "Job_Application_Tracker.csv"
XLSX_PATH = ROOT / "Job_Application_Tracker.xlsx"
RESPONSES_MD = ROOT / "state" / "email_apply_responses_20261201.md"

CHECKED_AT = "2026-12-01 11:30 UTC"
MARKER = "auto-reply received"

# company -> (inbound gmail message id, gmail timestamp, what it says, next action)
RESPONSES = {
    "Airtel": (
        "1a2315618bdf61b5",
        "2026-12-01T11:20:53Z",
        'Shalini Rai out-of-office auto-reply ("I will be out of the office.")',
        "Follow up in 7 days if no reply; re-send only if the OOO bounces back",
    ),
}

STATUS_SUFFIX = " - auto-reply received (out of office, no answer yet)"


def main() -> None:
    with open(CSV_PATH, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
        fields = list(rows[0].keys())

    changed = []
    for r in rows:
        company = (r.get("Company") or "").strip()
        if company not in RESPONSES or MARKER in r.get("Status", ""):
            continue
        mid, ts, what, nxt = RESPONSES[company]
        r["Status"] = r["Status"] + STATUS_SUFFIX
        r["Evidence"] = (
            f"{r['Evidence']}; inbound Gmail message {mid} from the recipient "
            f"({ts}): {what}. Checked {CHECKED_AT}: no bounce, no substantive reply."
        )
        r["Next action"] = nxt
        changed.append(r["Application ID"])

    with open(CSV_PATH, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, lineterminator="\r\n")
        w.writeheader()
        w.writerows(rows)

    # ------------------------------------------------------------- XLSX
    wb = load_workbook(XLSX_PATH)
    ws = wb["Applications"]
    HEADER_ROW = 4
    header = [c.value for c in ws[HEADER_ROW]]
    col = {name: header.index(name) + 1 for name in fields}

    by_id = {r["Application ID"]: r for r in rows}
    for row in range(HEADER_ROW + 1, ws.max_row + 1):
        aid = str(ws.cell(row=row, column=col["Application ID"]).value or "")
        if aid not in set(changed):
            continue
        r = by_id[aid]
        for name in ("Status", "Evidence", "Next action"):
            dst = ws.cell(row=row, column=col[name], value=r[name])
            src = ws.cell(row=row, column=col[name])
            dst._style = copy(src._style)
        ws.cell(row=row, column=col["Status"]).alignment = copy(
            ws.cell(row=row, column=col["Status"]).alignment
        )
    wb.save(XLSX_PATH)

    # ------------------------------------------------------------- markdown
    lines = [
        "# Inbound responses to the 61 email applications - checked 1 Dec 2026",
        "",
        f"Check time: {CHECKED_AT} (same day as the send, ~10 minutes after the last one).",
        "",
        "## What was searched",
        "",
        "| Search | Result |",
        "|---|---|",
        "| `after:2026/12/01 (from:<each of the 61 recipient addresses>)` | 1 message - Airtel auto-reply |",
        "| `from:(mailer-daemon OR postmaster OR \"Mail Delivery\")` | 0 messages |",
        "| bounce/failure subjects (undeliverable, delivery failure, returned mail, address not found, recipient rejected) | 0 messages |",
        "| `in:inbox subject:\"Application for\"` plus auto-reply/OOO subjects | 1 message - the same Airtel auto-reply |",
        "| spam folder, same window | 0 job-related messages |",
        "",
        "## Result",
        "",
        "- **Bounces: 0.** Every one of the 61 addresses accepted the message.",
        "- **Auto-replies: 1** (Airtel - Shalini Rai, out of office).",
        "- **Substantive replies: 0.**",
        "",
        "## The one response",
        "",
        "| Application | Company | Role | To | Inbound Gmail message | When | Content |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        company = (r.get("Company") or "").strip()
        if company not in RESPONSES:
            continue
        mid, ts, what, _ = RESPONSES[company]
        lines.append(
            f"| {r['Application ID']} | {company} | {r['Role']} | "
            f"recipient on {r['Job URL']} | {mid} | {ts} | {what} |"
        )
    lines += [
        "",
        "Tracker updated: the Airtel row's status now reads"
        f" `Submitted - sent by email (Gmail SENT folder){STATUS_SUFFIX}`,",
        "its evidence records the inbound message id, and its next action is a 7-day follow-up.",
        "",
        "Nothing else needed action: no undelivered mail to resend, and no recruiter",
        "reply waiting on an answer.",
    ]
    RESPONSES_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(f"tracker rows updated: {changed}")


if __name__ == "__main__":
    main()
