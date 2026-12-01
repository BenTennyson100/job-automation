#!/usr/bin/env python3
"""Extract all Ashby postings (job_id, title, location, employmentType, isListed)
from each board's server-rendered Apollo state, and save one jobs index.
"""
import re
import json
import sys
import requests

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36"}

ids = json.load(open("state/ashby_full_ids.json"))
postings = []
pat = re.compile(
    r'"id":"([0-9a-f-]{36})","title":"(.*?)","teamId":"[0-9a-f-]{36}"'
    r',"locationId":"[0-9a-f-]{36}","locationName":"(.*?)","workplaceType":(\w*?)'
    r'(?:,"isListed":(true|false))?(?:,"employmentType":"(\w+)")?'
)
backslash_u = "\\" + "u"
backslash_n = "\\" + "n"

for h in ids:
    r = requests.get("https://jobs.ashbyhq.com/" + h, headers=UA, timeout=25)
    if r.status_code != 200:
        print(h, r.status_code)
        continue
    for m in pat.finditer(r.text):
        title = m.group(2)
        if backslash_u in title or backslash_n in title:
            try:
                title = title.encode("latin-1", "ignore").decode("unicode_escape")
            except Exception:
                pass
        postings.append(
            {
                "handle": h,
                "job_id": m.group(1),
                "title": title,
                "location": m.group(3),
                "workplaceType": m.group(4) or "",
                "isListed": m.group(5) or "",
                "employmentType": m.group(6) or "",
            }
        )

json.dump(postings, open("state/ashby_postings.json", "w"), indent=1)
print("postings indexed:", len(postings))
