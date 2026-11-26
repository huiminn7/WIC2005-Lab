#!/usr/bin/env python3
"""Week 7 lab, Step 4 (fixed): add one ACL entry — and if the response gets lost, try again SAFELY.

The fix: one Idempotency-Key, chosen once before the first attempt and sent on every retry.
If a response is lost after the server applied the POST, the retry carries the same key, so
the server replays the first result (Idempotent-Replayed: true) instead of adding a duplicate.

Run it in the client container, with your token in the environment:
    python3 retry_naive.py NNNN

It looks careful: it retries when no response comes back, and waits when told to. Run it with the
API losing responses, then read the audit log. Your job in Step 4 is to make it safe.
"""
import os
import sys
import time
import uuid

import requests

API = os.environ.get("LAB_API_URL", "http://api:8000")
TOKEN = os.environ["LAB_API_TOKEN"]  # export LAB_API_TOKEN=... first; never write it in this file

if len(sys.argv) != 2 or not sys.argv[1].isdigit() or len(sys.argv[1]) != 4:
    sys.exit("usage: python3 retry_naive.py <last 4 digits of your student ID>")
NN = int(sys.argv[1][2:])

ENTRY = {
    "action": "deny",
    "src": f"10.{NN}.30.0/24",
    "dst": f"10.{NN}.20.0/24",
    "protocol": "tcp",
    "port": 22,
    "description": "guests may not SSH to servers",
}
KEY = f"guests-no-ssh-{uuid.uuid4()}"  # chosen ONCE, before attempt 1 — never a new one per attempt
HEADERS = {"Authorization": f"Bearer {TOKEN}", "Idempotency-Key": KEY}
print(f"Idempotency-Key: {KEY}")

for attempt in range(1, 6):
    try:
        r = requests.post(f"{API}/api/v1/acl/entries", json=ENTRY, headers=HEADERS, timeout=5)
    except requests.ConnectionError as e:
        print(f"attempt {attempt}: no response ({type(e).__name__}) — trying again")
        time.sleep(1)
        continue
    if r.status_code in (429, 503):
        wait = int(r.headers.get("Retry-After", "1"))
        print(f"attempt {attempt}: {r.status_code} — waiting {wait}s")
        time.sleep(wait)
        continue
    replayed = " (replayed: the server had already applied it)" if r.headers.get("Idempotent-Replayed") else ""
    print(f"attempt {attempt}: {r.status_code} {r.reason}{replayed}: {r.json()}")
    break
else:
    sys.exit("gave up after 5 attempts")
