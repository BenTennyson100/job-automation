"""Build the round-4 send list: the 34 technical-fit confirmed email-apply roles.

Subject = the subject the listing itself publishes in its "How to apply" mailto:
link (state/email_apply_round4_confirmed.json -> subject_hint), not one we invent.
Body = the same verified-facts template used for the round-3 sends.

Output: state/email_apply_pending_round4.json
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "state"
CONFIRMED = STATE / "email_apply_round4_confirmed.json"
OUT = STATE / "email_apply_pending_round4.json"

sys.path.insert(0, str(ROOT / "scripts"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from email_apply_compose import body_for  # noqa: E402


def main() -> int:
    data = json.loads(CONFIRMED.read_text(encoding="utf-8"))
    rows = data["technical_fit"]

    emails = []
    for r in rows:
        subject = (r.get("subject_hint") or "").strip()
        assert subject, f"missing listing subject for {r['company']}"
        assert r.get("apply_mailto"), f"no apply mailto for {r['company']}"
        assert r["apply_mailto"].lower() == r["email"].lower(), r["company"]
        emails.append({
            "company": r["company"],
            "role": r["title"],
            "to": r["email"],
            "subject": subject,
            "body": body_for(r["title"], r["company"], r["url"], r["location"]),
            "url": r["url"],
            "score": r.get("score", 0),
        })

    OUT.write_text(json.dumps({"count": len(emails), "emails": emails},
                              indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"{len(emails)} prepared -> {OUT}")
    for i, e in enumerate(emails, 1):
        print(f"{i:>2}. {e['company'][:26]:<26} | {e['to'][:38]:<38} | {e['subject']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
