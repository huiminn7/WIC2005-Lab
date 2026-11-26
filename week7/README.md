# Week 7: API fundamentals: lab and assignment

Student block: `10.0.0.0/16` and `fd00:5000::/32` (ID ending `5000`, so NN = 0).

## Files

| File | What it is |
|---|---|
| `labapi.py`, `retry_naive.py` | given by the course |
| `retry_safe.py` | Step 4: `retry_naive.py` made safe with an `Idempotency-Key` |
| `inventory.py` | Steps 5–6: reads every device, with `get_page()` and `get_all()` completed (see AI use) |
| `lab7/` | lab outputs: `network-inspect.txt`, `status.txt` (made by `make_status.sh`), `audit-step3.txt`, `audit-step4.txt`, `inventory.txt`, `expiry.txt`, `openapi.json` |
| `intent.yaml` | E1: my VLANs and ACL |
| `sync.py` | E2: makes the API match `intent.yaml` |
| `evidence.ps1`, `evidence.sh` | E3: restart the API fresh and record each evidence file |
| `evidence/` | E3: `dry-run.txt`, `apply.txt`, `second-run.txt`, `expiry.txt` |

How to run (credentials only in the environment):
```bash
export LAB_USERNAME=netops LAB_PASSWORD=netops-pass    # typed in the shell, never saved in a file
python3 sync.py intent.yaml --dry-run
python3 sync.py intent.yaml
```

---

## Lab wrap-up

### 1. What does `docker network inspect apilab` show, and how is it built from Week 6's building blocks?

It shows a network with the `bridge` driver, its subnet and gateway (`172.20.0.0/16`, gateway `172.20.0.1`), and two containers: `api` at `172.20.0.2/16` and `client` at `172.20.0.3/16` (saved in `lab7/network-inspect.txt`), each with its own MAC address.

That is Week 6's pieces put together by Docker: each container runs in its own **network namespace** (its own interfaces, addresses and routes); a **veth pair** connects each namespace to the host; and the host end of each veth is plugged into a **Linux bridge** (`br-…`) that Docker made for `apilab`, which switches frames between the containers. On top of that, Docker runs a small **DNS** server on user-made networks, which is why the client can reach the API by the name `api`.

### 2. For each status code in Step 2, what should a client do next, and which should it never retry?

| Code | What I did to get it | What it means | What the client should do |
|---|---|---|---|
| 404 | GET `/vlans/77` | no such resource | check the URL or ID |
| 405 | POST to `/vlans/10` | method not allowed here | use a method from the `Allow` header (GET, PUT, PATCH, DELETE) |
| 400 | POST with broken JSON | malformed request | fix the code that builds the body |
| 422 | PUT VLAN 5000 | well-formed, invalid value (VLAN 1–4094) | fix the data |
| 409 | POST VLAN 10, which exists | conflicts with current state | read the state, then decide (here: PUT instead) |
| 403 | PUT as `viewer` | authenticated, but not allowed | get the right permission; don't retry |
| 429 | 10 GETs in a row | rate limited (5/s per token) | wait `Retry-After` seconds, then send the same request again |

**Never retry unchanged:** 400, 403, 404, 405, 409, 422. They're about the request itself, so sending it again gives the same answer. 429 is the exception among the 4xx codes: it's safe to retry after waiting, because the server rejected the request before doing anything.

### 3. Why did `retry_naive.py` create duplicates, and how exactly does the fix prevent them? Why must the key be chosen once, before the first attempt?

With `lose_responses` on, the server **applies** the POST and writes it to the audit, then closes the connection without replying. From the client's side that looks exactly like "the request never arrived". `retry_naive.py` POSTs again, and because POST isn't idempotent, each retry adds another identical entry. In my run, 3 runs of `retry_naive.py` left 8 entries in the audit (ids 4 to 11), when there should have been 3.

`retry_safe.py` creates one `Idempotency-Key` (`guests-no-ssh-<uuid>`) **before** the loop and sends it on every attempt. When a retry arrives with a key the server has already seen (and the same body), it doesn't add another entry. It replays the first result, with `Idempotent-Replayed: true`. `audit-step4.txt` shows 3 writes for 3 runs: one change per run, however many retries.

The key has to be chosen once, before attempt 1, because it identifies the *change*, not the attempt. If each attempt made a new key, the server would see every retry as a new request, which is the naive bug again.

### 4. How many requests did `inventory.py` send, and why more than the number of pages?

It read 200 devices in 31 requests (`lab7/inventory.txt`). At `limit=10` that's 20 pages. The extra requests are the login, the retries after 503s (chaos at 20%), and the repeats after 429s, where the client was going faster than 5 requests a second. Every one is counted in `self.requests`. In `lab7/expiry.txt` (5-second tokens, 2 requests/s) it took 30 requests, because it also had to log in again once after a 401, and it hit the stricter rate limit (429) nine times.

### 5. What did you find in the OpenAPI document that you'd never have guessed?

The devices endpoint has a **`site` query parameter** (`kl-hq`, `pj-dc`, `penang`, `johor`). For example, `GET /api/v1/devices?site=penang&limit=50` returned only Penang devices, and `X-Total-Count` counted only that site. I also found that the largest `limit` is **50**, that `/api/v1/acl/entries/{id}` allows only **GET and DELETE** (an entry can't be edited, only deleted and added again), and that reusing an `Idempotency-Key` with a **different body is rejected with 422**.

---

## E4: Explaining `sync.py`

### 1. How does `sync.py` decide what to change?

`sync.py` reads the intent and the API's current state, and `make_plan()` compares them:

- **VLANs** (VLAN 1 ignored): in the intent but not on the API → create with `PUT /vlans/{id}`; on both with a different name → rename with `PUT`; on the API but not in the intent → `DELETE`.
- **ACL entries**: compared after filling in the API's defaults (`protocol: any`, `port: null`, `description: ""`), ignoring the server's `id`. An ACL is **ordered** (first match wins), so it keeps the longest prefix of current entries that already matches the intent, in order, deletes everything after that, and POSTs the remaining intent entries in order. That also removes duplicates and wrong-order entries.

Examples from `evidence/dry-run.txt` and `evidence/apply.txt`:
- **Created:** VLAN 40 `voice` wasn't on the fresh API (it starts with 1, 10, 20, 99), so the plan said `create VLAN 40 voice` → `PUT /api/v1/vlans/40`.
- **Renamed:** VLAN 20 was `servers` on the API and `servers-dc` in my intent → `PUT /api/v1/vlans/20` with the new name.
- **Deleted:** VLAN 99 `old-guest` isn't in my intent → `DELETE /api/v1/vlans/99`. In `evidence/apply.txt` (chaos on) that DELETE first got a 503, then its response was lost; the retry got **404**, and `sync.py` treated that as "already gone". The audit shows VLAN 99 deleted exactly once (seq 10).
- **ACL:** the fresh API has no entries, so the matching prefix is empty and all 4 entries are POSTed in order, e.g. `deny 10.0.30.0/24 -> 10.0.20.0/24 tcp/22`.

After applying, it reads everything back and plans again. An empty plan prints `RESULT: MATCH`; anything left prints `MISMATCH` and exits with code 1.

### 2. For each kind of request, why is it safe to retry, or why isn't it retried?

All requests go through one function, `Client.request()`:

| Request | Retried after a lost response? | Why |
|---|---|---|
| `GET` (read state, verify) | yes | it changes nothing |
| `PUT /vlans/{id}` | yes | idempotent: it sets the whole VLAN to the same state however many times it's sent (the 2nd time is 200, and nothing new appears in the audit) |
| `DELETE /vlans/{id}`, `DELETE /acl/entries/{id}` | yes | idempotent: once it's gone it stays gone; a 404 on the retry is treated as success |
| `POST /acl/entries` | **only because it carries an `Idempotency-Key`** | a retry with the same key and body is replayed, not applied again |
| a POST without a key | **no** | `sync.py` stops and asks you to rerun rather than risk a duplicate (it never sends one, but the rule is in the code) |
| `POST /auth/token` | yes | a second login only makes a second token, which changes nothing |

401, 429 and 503 are different from a lost response: the server rejects those **before** changing anything (auth, rate limit and the chaos 503 are checked first in `labapi.py`). So `sync.py` always resends after them: it logs in again on 401, waits `Retry-After` on 429, and backs off (1, 2, 4, 8 s plus jitter, up to 8 tries) on 503. Any other 4xx stops the script, because retrying wouldn't help. Every retry loop is bounded: at most 8 tries for 503s and lost responses, and at most 30 for 429s and expired tokens, so a misbehaving API can't make `sync.py` hang forever.

Before any of this, `load_intent()` validates the whole intent file locally: VLAN ids 2–4094 and unique, names matching `^[A-Za-z0-9_-]{1,32}$`, ACL actions and protocols, ports only with tcp/udp and 1–65535, every src/dst inside my block `10.0.0.0/16`, no duplicate ACL entries, and the minimum counts (6 VLANs, 4 ACL entries, a permit, a deny, one with a port). An invalid file stops with a list of problems before a single request is sent, so a typo can't half-apply a change.

### 3. VLANs have PUT; ACL entries only have POST. How did that change the design, and how do you choose each Idempotency-Key?

A VLAN's URL is its ID, which I choose (`/vlans/40`), so I can always say "VLAN 40 *is* voice" with PUT. That's desired state, so it's naturally safe to repeat. An ACL entry's ID is chosen by the server, so the only way to add one is POST to the collection, which isn't idempotent. That's why ACL POSTs need keys and VLANs don't. It's also why changing an ACL entry means delete + add.

Each key is `sync-<run id>-<first 12 hex chars of the SHA-256 of the entry>`. The run id is a random UUID made once when `sync.py` starts, so the key is fixed **before the first attempt** and reused on every retry of that entry in that run. The JSON body is built once per step, so retries send identical bytes (the server fingerprints the raw body, and the same key with a different body gives 422).

- **A new key for every attempt:** every retry would look new, and a lost response would cause a duplicate entry, as in `retry_naive.py`.
- **The same key for every run** (e.g. just the hash of the entry): suppose run 1 adds an entry with key K and someone later deletes it. Run 2 sees it missing and POSTs it with key K again, and the server **replays the old 201 without creating anything**. The verify step would then report MISMATCH forever. A per-run id avoids that.

### 4. What happens if two people run `sync.py` with different intents at the same moment? What would the API need?

Both runs read the same state, plan separately and write in an interleaved order. For VLANs the last PUT/DELETE wins, so the result is a mix of the two intents. For the ACL it's worse: each run may delete the other's entries and add its own, leaving both sets, duplicates or a wrong order. Each run's verify step may even report a mismatch caused by the other run. Nothing in this API detects that.

To make it safe, the API would need **concurrency control**, for example:
- **Optimistic locking:** a version or `ETag` on the VLAN and ACL collections; the client sends `If-Match: <version it read>` on every write, and the server refuses with **412 Precondition Failed** if someone changed it in between, so the client re-reads and re-plans;
- or a **lock / lease** that one client takes before planning;
- or **transactions:** edit a candidate configuration and commit it atomically, as NETCONF does (Week 9).

### 5. Where are your credentials, and how did you make sure no token or password is in the repository?

- `sync.py`, `inventory.py` and the evidence scripts read `LAB_USERNAME` / `LAB_PASSWORD` (and `LAB_API_TOKEN` for the Step 4 scripts) from **environment variables**, set with `export` in the container shell or `$env:` in PowerShell. They are never written to a file.
- Tokens exist only in memory or in a shell variable, and they expire.
- `devices.json` (output) is in `.gitignore`.
- Before pushing I searched the whole history:
  ```
  git log -p | Select-String -Pattern "lab_[0-9a-f]{32}"     →  no matches: no token was ever committed
  git log -p | Select-String -Pattern "netops-pass"          →  only the course's demo account: in labapi.py (USERS),
                                                                 inventory.py's docstring, and usage comments/examples
                                                                 in evidence.ps1, README.md and an early make_status.sh
  ```
  `netops-pass` is the course's published lab demo password (it's in the course's own `labapi.py`), not a real secret, and it only appears in comments and usage examples. One early version of `lab7/make_status.sh` had it inline; I changed that script to read it from the environment too. No token was ever committed.

---

## AI use

<!-- Level 3 (Open): declare the tools and what they did. Edit this to match what you actually did. -->
I used **Claude** (Anthropic) as a study aid and coding assistant for this week:
- explaining the lecture and lab steps and what to expect at each one;
- drafting `retry_safe.py`, the `get_page()` and `get_all()` parts of `inventory.py`, `sync.py`, and the `evidence.ps1` / `evidence.sh` scripts;
- drafting an outline of these README answers.

I ran every lab step and every evidence run myself on my own API (`--id 5000`), designed my own `intent.yaml`, read and tested the code, and rewrote the answers in my own words using my own outputs. I can explain every part of what I submitted.
