#!/usr/bin/env python3
"""Week 7 assignment: make the lab API hold exactly what intent.yaml says.

    python3 sync.py intent.yaml --dry-run    # read the API, print the plan, change nothing
    python3 sync.py intent.yaml              # plan, apply, then read back and check

Credentials come from the environment, never from this file:
    LAB_API_URL   (default http://api:8000)
    LAB_USERNAME, LAB_PASSWORD

How it stays safe:
  * VLANs are written with PUT (create or rename) and DELETE: both idempotent, so retrying is safe.
  * ACL entries can only be POSTed, so every POST carries an Idempotency-Key chosen once per entry
    per run, before the first attempt. A retry after a lost response is replayed, not re-applied.
  * 401 -> log in again; 429 -> wait Retry-After; 503 or no response -> back off and retry, but a
    lost response is only retried if the request is idempotent or carries an Idempotency-Key.
  * A second run finds nothing to change, so it sends no writes at all.
"""
import argparse
import ipaddress
import re
import hashlib
import json
import os
import random
import sys
import time
import uuid

import requests
import yaml

API = os.environ.get("LAB_API_URL", "http://api:8000").rstrip("/")
MAX_TRIES = 8                      # for 503s and lost responses, per request
MAX_WAITS = 30                     # for 429s and expired tokens, per request: never loop forever
IDEMPOTENT = {"GET", "PUT", "DELETE"}
ACL_FIELDS = ("action", "src", "dst", "protocol", "port", "description")


# ---------------------------------------------------------------- talking to the API
class Client:
    def __init__(self):
        self.token = None
        self.sent = 0              # every HTTP request, retries included
        self.writes = 0            # PUT/POST/DELETE requests that succeeded

    def login(self):
        try:
            user, password = os.environ["LAB_USERNAME"], os.environ["LAB_PASSWORD"]
        except KeyError:
            sys.exit("Set LAB_USERNAME and LAB_PASSWORD in the environment first.")
        for attempt in range(1, MAX_TRIES + 1):
            self.sent += 1
            try:
                r = requests.post(f"{API}/api/v1/auth/token",
                                  json={"username": user, "password": password}, timeout=5)
            except (requests.ConnectionError, requests.Timeout):
                time.sleep(backoff(attempt))   # logging in twice only makes a second token: harmless
                continue
            if r.status_code == 401:
                sys.exit("Login failed: check LAB_USERNAME and LAB_PASSWORD.")
            r.raise_for_status()
            self.token = r.json()["token"]
            print(f"  (logged in as {user})")
            return
        sys.exit("Could not log in: the API isn't answering.")

    def request(self, method, path, body=None, key=None):
        """Send one request until it succeeds. Return the response (or None for an 'already gone' DELETE).

        body is sent as the SAME bytes on every attempt (the server fingerprints the raw body
        for Idempotency-Key). key, if given, goes in the Idempotency-Key header on every attempt.
        """
        if self.token is None:
            self.login()
        data = None if body is None else json.dumps(body, sort_keys=True).encode()
        retry_if_lost = method in IDEMPOTENT or key is not None
        failures = 0
        waits = 0                         # 429s and 401s so far: bounded too
        while True:
            if waits >= MAX_WAITS:
                sys.exit(f"{method} {path}: still rate-limited or unauthorised after {waits} tries, giving up.")
            headers = {"Authorization": f"Bearer {self.token}"}
            if data is not None:
                headers["Content-Type"] = "application/json"
            if key:
                headers["Idempotency-Key"] = key
            self.sent += 1
            try:
                r = requests.request(method, API + path, data=data, headers=headers, timeout=5)
            except (requests.ConnectionError, requests.Timeout) as e:
                if not retry_if_lost:
                    sys.exit(f"{method} {path}: no response ({type(e).__name__}), and it isn't safe to "
                             f"retry. Read the state and run sync.py again.")
                failures += 1
                if failures >= MAX_TRIES:
                    sys.exit(f"{method} {path}: no response after {failures} tries, giving up.")
                wait = backoff(failures)
                print(f"    no response: it may or may not have been applied; safe to retry, in {wait:.1f}s")
                time.sleep(wait)
                continue
            if r.status_code == 401:          # expired token: the server rejected it before doing anything
                waits += 1
                print("    401: token expired, logging in again")
                self.login()
                continue
            if r.status_code == 429:          # rate limited: also rejected before doing anything
                waits += 1
                try:
                    wait = min(max(int(r.headers.get("Retry-After", "1")), 1), 30)   # sane bounds
                except ValueError:
                    wait = 1
                print(f"    429: rate limited, waiting {wait}s")
                time.sleep(wait)
                continue
            if r.status_code == 503:          # server unavailable: nothing was applied
                failures += 1
                if failures >= MAX_TRIES:
                    sys.exit(f"{method} {path}: 503 after {failures} tries, giving up.")
                wait = backoff(failures)
                print(f"    503: retrying in {wait:.1f}s")
                time.sleep(wait)
                continue
            if method == "DELETE" and r.status_code == 404:
                print("    404: already gone (an earlier attempt worked, or someone else deleted it)")
                return None
            if r.status_code >= 400:          # 400, 403, 409, 422...: retrying won't help
                sys.exit(f"{method} {path} failed: {r.status_code} {r.text.strip()}")
            if method != "GET":
                self.writes += 1
                if r.headers.get("Idempotent-Replayed"):
                    print("    (replayed: the server had already applied this one)")
            return r

    def get_all(self, path):
        """GET a collection, following 'next' links to the end."""
        items, url = [], path
        while url:
            body = self.request("GET", url).json()
            items.extend(body["items"])
            url = body.get("next")
            if url and url.startswith("http"):
                url = url[url.index("/api/"):]   # keep our own base URL
        return items


def backoff(n):
    """1, 2, 4, 8... seconds (capped at 8), plus a little randomness so clients don't retry in step."""
    return min(2 ** (n - 1), 8) + random.uniform(0, 0.5)


# ---------------------------------------------------------------- intent and state
def acl_key(e):
    """An ACL entry as a comparable tuple, with the API's defaults filled in."""
    return (e["action"], e["src"], e["dst"], e.get("protocol") or "any", e.get("port"),
            e.get("description") or "")


def acl_body(t):
    return dict(zip(ACL_FIELDS, t))


NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")


def load_intent(path):
    """Read intent.yaml and check every rule BEFORE anything is sent to the API."""
    with open(path) as f:
        intent = yaml.safe_load(f) or {}
    errors = []
    last4 = str(intent.get("student_id_last4", ""))
    if not re.fullmatch(r"\d{4}", last4):
        errors.append("student_id_last4 must be the last 4 digits of your student ID, in quotes")
        block = None
    else:
        block = ipaddress.ip_network(f"10.{int(last4[2:])}.0.0/16")

    vlans = {}
    for v in intent.get("vlans") or []:
        try:
            vid, name = int(v["id"]), v["name"]
        except (KeyError, TypeError, ValueError):
            errors.append(f"VLAN {v}: needs an integer id and a name")
            continue
        if not 2 <= vid <= 4094:
            errors.append(f"VLAN {vid}: id must be 2 to 4094 (VLAN 1 belongs to the API)")
        if not isinstance(name, str) or not NAME_RE.match(name):
            errors.append(f"VLAN {vid}: name must be 1-32 letters, digits, '-' or '_'")
        if vid in vlans:
            errors.append(f"VLAN {vid} appears twice")
        vlans[vid] = str(name)
    if len(vlans) < 6:
        errors.append(f"need at least 6 VLANs, found {len(vlans)}")

    acl = []
    for i, e in enumerate(intent.get("acl") or [], start=1):
        where = f"ACL entry #{i}"
        if not isinstance(e, dict):
            errors.append(f"{where}: must be a mapping"); continue
        if e.get("action") not in ("permit", "deny"):
            errors.append(f"{where}: action must be permit or deny")
        for f in ("src", "dst"):
            try:
                net = ipaddress.ip_network(str(e.get(f)), strict=True)
                if block is not None and not net.subnet_of(block):
                    errors.append(f"{where}: {f} {net} is outside your block {block}")
            except (ValueError, TypeError):
                errors.append(f"{where}: {f} must be a network such as 10.NN.10.0/24")
        proto = e.get("protocol") or "any"
        if proto not in ("any", "tcp", "udp", "icmp"):
            errors.append(f"{where}: protocol must be any, tcp, udp or icmp")
        port = e.get("port")
        if port is not None and (proto not in ("tcp", "udp") or not isinstance(port, int) or not 1 <= port <= 65535):
            errors.append(f"{where}: port must be 1-65535, and only with tcp or udp")
        if not isinstance(e.get("description", ""), str):
            errors.append(f"{where}: description must be text")
        try:
            t = acl_key(e)
        except KeyError:
            continue                      # already reported above
        if t in acl:
            errors.append(f"{where} is a duplicate of an earlier entry")
        acl.append(t)
    if len(acl) < 4:
        errors.append(f"need at least 4 ACL entries, found {len(acl)}")
    actions = {e.get("action") for e in intent.get("acl") or [] if isinstance(e, dict)}
    if not {"permit", "deny"} <= actions:
        errors.append("need at least one permit and one deny ACL entry")
    if not any(isinstance(e, dict) and e.get("port") is not None for e in intent.get("acl") or []):
        errors.append("need at least one ACL entry with a port")

    if errors:
        print(f"{path} is not valid, nothing was sent to the API:")
        for m in errors:
            print(f"  - {m}")
        sys.exit(2)
    return vlans, acl


def read_state(c):
    vlans = {v["id"]: v["name"] for v in c.get_all("/api/v1/vlans") if v["id"] != 1}
    acl = sorted(c.get_all("/api/v1/acl/entries"), key=lambda e: e["id"])
    return vlans, acl


def make_plan(want_vlans, want_acl, have_vlans, have_acl):
    """Return a list of (description, method, path, body, is_acl_post) steps."""
    plan = []
    # ACL first: deletions, then additions. The ACL is ORDERED (first match wins), so keep the
    # longest prefix that already matches the intent, and rebuild everything after it.
    have = [acl_key(e) for e in have_acl]
    keep = 0
    while keep < min(len(have), len(want_acl)) and have[keep] == want_acl[keep]:
        keep += 1
    for e in have_acl[keep:]:
        plan.append((f"delete ACL entry {e['id']}: {fmt_acl(acl_key(e))}",
                     "DELETE", f"/api/v1/acl/entries/{e['id']}", None, False))
    for i, t in enumerate(want_acl[keep:], start=keep + 1):
        plan.append((f"add ACL entry #{i}: {fmt_acl(t)}", "POST", "/api/v1/acl/entries", acl_body(t), True))
    # VLANs: create or rename with PUT, delete what isn't in the intent.
    for vid in sorted(want_vlans):
        if vid not in have_vlans:
            plan.append((f"create VLAN {vid} {want_vlans[vid]}", "PUT", f"/api/v1/vlans/{vid}",
                         {"name": want_vlans[vid]}, False))
        elif have_vlans[vid] != want_vlans[vid]:
            plan.append((f"rename VLAN {vid} {have_vlans[vid]} -> {want_vlans[vid]}", "PUT",
                         f"/api/v1/vlans/{vid}", {"name": want_vlans[vid]}, False))
    for vid in sorted(set(have_vlans) - set(want_vlans)):
        plan.append((f"delete VLAN {vid} {have_vlans[vid]}", "DELETE", f"/api/v1/vlans/{vid}", None, False))
    return plan


def fmt_acl(t):
    action, src, dst, proto, port, desc = t
    return f"{action} {src} -> {dst} {proto}{'' if port is None else '/' + str(port)}" + (f" ({desc})" if desc else "")


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description="Make the lab API match intent.yaml")
    ap.add_argument("intent", help="the intent file, e.g. intent.yaml")
    ap.add_argument("--dry-run", action="store_true", help="print the plan and change nothing")
    args = ap.parse_args()

    want_vlans, want_acl = load_intent(args.intent)
    c = Client()
    print(f"Reading the current state from {API}")
    have_vlans, have_acl = read_state(c)
    plan = make_plan(want_vlans, want_acl, have_vlans, have_acl)

    print(f"\nPlan: {len(plan)} change(s)")
    for desc, *_ in plan:
        print(f"  - {desc}")
    if not plan:
        print("  (nothing to do: the API already matches the intent; no writes sent)")
    if args.dry_run:
        print(f"\nDry run: nothing changed. {c.sent} requests sent, all reads.")
        return

    run_id = uuid.uuid4().hex[:8]   # new every run, so an old key can never replay an old result
    if plan:
        print(f"\nApplying (run {run_id})")
    for desc, method, path, body, is_post in plan:
        key = None
        if is_post:
            # One key per entry per run, chosen BEFORE the first attempt and reused on every retry.
            digest = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:12]
            key = f"sync-{run_id}-{digest}"
        print(f"  {desc}" + (f"  [Idempotency-Key {key}]" if key else ""))
        c.request(method, path, body, key)

    print("\nChecking: reading the state back")
    have_vlans, have_acl = read_state(c)
    left = make_plan(want_vlans, want_acl, have_vlans, have_acl)
    print(f"  VLANs: {', '.join(f'{v} {n}' for v, n in sorted(have_vlans.items())) or '(none)'}")
    for e in have_acl:
        print(f"  ACL {e['id']}: {fmt_acl(acl_key(e))}")
    print(f"\n{c.sent} requests sent, {c.writes} writes confirmed.")
    if left:
        print("RESULT: MISMATCH, still to do:")
        for desc, *_ in left:
            print(f"  - {desc}")
        sys.exit(1)
    print("RESULT: MATCH, the API holds exactly the intent.")


if __name__ == "__main__":
    main()
