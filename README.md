# Job Application Machine

An evidence-first job-application pipeline. It finds real listings that publish an
application email, proves the email is the listed channel by keeping the listing URL
and the poster's own "How to apply" instruction, sends nothing without your approval,
and logs every application to a tracker you can audit.

Built and used for a real campaign: **88 verified applications** (67 on ATS/Wellfound
forms, 31 by email), with bounces and replies checked afterwards instead of assumed.

---

## What it does, in order

| Step | Command | What it proves |
| --- | --- | --- |
| 1. Harvest | `python scripts/hiredoor_harvest.py` | Listing has a real `mailto:` to the employer **and** schema.org `JobPosting` data. Keeps the URL as proof. |
| 2. Shortlist | `python scripts/email_apply_shortlist.py` | Drops expired, senior, non-technical and already-applied roles. Scores entry-level fit. |
| 3. Enrich | `python scripts/email_apply_enrich.py` | Opens each listing and reads its "How to apply" text: email required? which subject line? form-only? |
| 4. Confirm | *(review the table)* | You see company, role, address and required subject **before** anything is sent. |
| 5. Prepare | `python scripts/email_apply_final.py --all` | Builds the exact `to` / `subject` / `body` for each confirmed role. |
| 6. Send | your mail client, or an agent with a mail integration | One email per role, resume attached, subject exactly as the listing asked. |
| 7. Log | `python scripts/add_email_apps_to_tracker.py` | Rows in `Job_Application_Tracker.csv` / `.xlsx` with the Gmail message ID as evidence. |
| 8. Verify | search your mailbox for `mailer-daemon`, bounces, and replies | Silence is not success; bounces and replies are facts you can check. |

Every step is separate and re-runnable. Nothing is auto-submitted, and no step
invents a company, a contact or a skill.

---

## Quickstart

Requires **Python 3.11+** (3.13 tested) and `pip`.

```bash
git clone https://github.com/Ranjithsingh2004/job-application-machine.git
cd job-application-machine

python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt

# 1. Your profile (the pipeline sends applications as YOU)
cp config/candidate.example.json config/candidate.json   # then edit every field
cp config/email_body.example.txt config/email_body.txt   # then edit every line

# 2. Your resume (PDF), then point config/candidate.json -> resume_path at it

# 3. Find listings that accept email applications
python scripts/hiredoor_harvest.py --workers 20
```

`config/candidate.json` and `config/email_body.txt` are git-ignored, so your phone
number, address and bio never get committed.

### Driving it with an AI agent

Open this repo and paste the master prompt from **[PROMPT.md](PROMPT.md)**. It tells
the agent the order of operations, what counts as proof, and the hard rule that it
must show you the confirmed email-apply list before sending anything.

---

## The one rule

**A listing counts as email-apply only if the listing itself says to apply by
email.** That means a `mailto:` link to the employer's address on the posting,
plus the poster's instruction text, plus the URL you can re-open later. Company
directories, guessed `careers@` addresses and "apply here" forms are not email
applications, and the tracker never labels them as such.

The pipeline also never:

- invents experience, projects, dates or seniority (`years_experience_claimed` is
  `null` on purpose);
- claims visa sponsorship, notice-period flexibility or consent you did not give;
- reports "applied" from a send attempt alone - a sent-folder record proves
  *sending*, and the tracker says exactly that.

---

## Repository map

```
run_wellfound.py            Wellfound browser agent, manual, 5-job cap   (docs/WELLFOUND_AGENT.md)
run_wellfound.cmd           double-click wrapper for the above
wf_agent/                   lock, history, screening, browser automation
scripts/hiredoor_harvest.py     sitemap -> listings with a public application email
scripts/email_apply_shortlist.py entry-level filter + fit score
scripts/email_apply_enrich.py    reads each listing's "How to apply"
scripts/email_apply_final.py     builds per-role to/subject/body
scripts/email_apply_compose.py   alternative composer for the shortlist
scripts/add_email_apps_to_tracker.py  appends rows + updates the Summary sheet
scripts/ashby_*.py, ats_*.py, hn_*.py, job_feeds.py   ATS / HN "Who is hiring" / feed scanners
scripts/build_tracker.py     rebuilds the workbook from tracker_queue.csv
config/candidate.example.json  profile template (copy, then fill in)
config/email_body.example.txt  email body template with {company}/{role}/{placeholders}
Job_Application_Tracker.csv/.xlsx  the campaign record - 88 applications with evidence
state/                      run data; only the useful JSON history is tracked
tests/                      pytest suite (49 tests)
docs/WELLFOUND_AGENT.md     the Wellfound agent's design notes
```

## Data and privacy

- `.env` holds API keys (e.g. `NVIDIA_API_KEY`) and is never committed.
- `state/` holds run data. The tracked files are history, harvested listings and
  the shortlist/enriched/final JSON; everything else stays local.
- The tracker contains real companies, addresses and message IDs - worth keeping
  in a private repository if you fork this.

## Troubleshooting

| Symptom | Cause / fix |
| --- | --- |
| Harvest crawls slowly (~0.5 pages/s) | The site rate-limits per connection. Raising `--workers` does not help; let it run and re-run later - it resumes by skipping URLs already saved. |
| `0 email-apply` for a run of pages | Many listings are form-only or omit JSON-LD; they are skipped rather than guessed. |
| Fetch errors on some pages | Transient timeouts. Failed URLs are not marked done, so the next run retries them automatically. |
| Gmail send rejects a local path for the attachment | Attach from the mail client, or upload the file first and send by its remote handle. |
| `pytest` is slow (~2.5 min) | The browser-agent tests run real lock/timeout logic; that is expected. |

## Contact

Maintainer: Ranjith Singh - [ranjithsingh5424@gmail.com](mailto:ranjithsingh5424@gmail.com)
Repo access / handover questions: **harshityuvraj10@gmail.com**
