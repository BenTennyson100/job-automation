"""Build the round-4 review sheet: confirmed email-apply roles, split by fit.

Reads state/email_apply_enriched.json (round-4 shortlist, 44 rows) and writes
state/email_apply_round4_confirmed.md plus state/email_apply_round4_confirmed.json.
Nothing is sent from here; this is the list to approve first.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "state"
ENRICHED = STATE / "email_apply_enriched.json"
FINAL = STATE / "email_apply_final.json"
OUT_MD = STATE / "email_apply_round4_confirmed.md"
OUT_JSON = STATE / "email_apply_round4_confirmed.json"

# Same exclusion logic as the round-3 send: roles that are confirmed email-apply
# but not technical / not the target profile.
OFF_TARGET = re.compile(
    r"\b(founder'?s office|seo|search engine|customer success|product growth|"
    r"management trainee|research associate|data collection|data transformation|"
    r"business analyst|financial analyst|marketplace|client management|"
    r"product research|content|sales|marketing)\b",
    re.I,
)


def main() -> None:
    rows = json.loads(ENRICHED.read_text(encoding="utf-8"))["rows"]
    confirmed = [r for r in rows if r.get("email_channel")]

    already = {(e.get("company") or "").strip().lower()
               for e in json.loads(FINAL.read_text(encoding="utf-8"))["emails"]}
    re_sends = [r["company"] for r in confirmed
                if r["company"].strip().lower() in already]

    fit, off = [], []
    for r in confirmed:
        (off if OFF_TARGET.search(r["title"]) else fit).append(r)

    fit.sort(key=lambda r: (-r["score"], r["company"]))
    off.sort(key=lambda r: (-r["score"], r["company"]))

    def table(items: list[dict]) -> list[str]:
        out = ["| # | Company | Role | Email | Subject the listing asks for | Location | Score |",
               "|---|---------|------|-------|------------------------------|----------|-------|"]
        for i, r in enumerate(items, 1):
            out.append(
                f"| {i} | {r['company']} | {r['title']} | {r['email']} | "
                f"{r['subject_hint']} | {r['location']} | {r['score']} |"
            )
        return out

    lines = [
        "# HireDoor round 4 - confirmed email-apply roles (not sent)",
        "",
        "Harvest round 4 added 32 new email-apply listings (314 live listings in total).",
        f"Shortlist: 44 rows. Enriched: {len(confirmed)} confirm an emailing address in the",
        "listing's own \"How to apply\" bar (a real `mailto:` link), and each row's required",
        "subject was read straight out of that link's `subject=` parameter.",
        "",
        f"- Technical fit: **{len(fit)}**",
        f"- Off-target but technically email-apply: **{len(off)}**",
        f"- Already emailed in an earlier round (would be re-sends): **{len(re_sends)}**"
        + (f" - {', '.join(re_sends)}" if re_sends else ""),
        "",
        "## Technical fit - recommended to send",
        "",
        *table(fit),
        "",
        "## Off-target - would be skipped by default",
        "",
        *table(off),
        "",
        "## Dropped during enrichment (no email channel on the live page)",
        "",
    ]
    for r in rows:
        if r.get("email_channel"):
            continue
        why = ("page has no \"How to apply\" section at all - application form only"
               if not r.get("instruction") and not r.get("subject_hint")
               else "apply bar offers no mailto:")
        lines.append(f"- {r['company']} - {r['title']} - {why} - {r['url']}")

    OUT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")
    OUT_JSON.write_text(json.dumps(
        {"count": len(confirmed), "technical_fit": fit, "off_target": off},
        indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"confirmed {len(confirmed)} | technical fit {len(fit)} | off-target {len(off)} "
          f"| re-sends {len(re_sends)}")
    for r in fit:
        print(f"  [{r['score']}] {r['company'][:26]:<26} | {r['title'][:40]:<40} | {r['email']}")


if __name__ == "__main__":
    main()
