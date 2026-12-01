#!/usr/bin/env python3
"""Fetch one or more Ashby job pages, dump description (first 1200 chars),
location, and the embedded AshbyConfig payload (applicationFormDefinition etc.)
for each job id given on the command line. Read-only.
"""
import re
import json
import sys
import requests

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36"}

posts = {p["job_id"]: p for p in json.load(open("state/ashby_postings.json"))}

for jid in sys.argv[1:]:
    p = posts.get(jid)
    if not p:
        print("unknown id", jid)
        continue
    url = f"https://jobs.ashbyhq.com/{p['handle']}/{jid}"
    r = requests.get(url, headers=UA, timeout=25)
    print("=" * 100)
    print(p["handle"], "|", p["title"], "|", p["location"], "|", url)
    print("status", r.status_code, "len", len(r.text))
    m = re.search(r"<script[^>]*type=\"application/json\"[^>]*>(.{100,}?)</script>", r.text, re.S)
    if m:
        raw = m.group(1)
        try:
            data = json.loads(raw)
        except Exception as exc:
            print("json parse failed:", exc)
            data = {}
        # find any keys about the application
        def walk(o, path=""):
            if isinstance(o, dict):
                for k, v in o.items():
                    if isinstance(v, (dict, list)):
                        walk(v, path + "/" + str(k))
                    else:
                        if path.count("/") <= 5:
                            print("  ", path + "/" + str(k), "=", str(v)[:120])
            elif isinstance(o, list):
                for i, v in enumerate(o[:3]):
                    walk(v, path + f"[{i}]")

        walk(data)
    else:
        print("no embedded JSON script")
