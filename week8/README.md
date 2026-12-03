# Week 8 — Give your intent a schema

My Week 7 `intent.yaml` kept its rules in comments, and `sync.py` checked them in Python. This week the rules live in a YANG model, `wic2005-intent.yang`, and the model is a gate in front of the network: an intent that breaks it never gets as far as a plan or a request to the API.

Student ID ending 5000, so NN = 0 and my block is 10.0.0.0/16.

## What's here

| File | What it is |
|---|---|
| `wic2005-intent.yang` | The model (revision 2). `pyang --strict` is clean |
| `old/wic2005-intent.yang` | Revision 1, kept to check that revision 2 is backward compatible |
| `old/example-wifi.yang` | From the lab, Step 7 |
| `intent.yaml` | My intent, from Week 7 |
| `validate.py` | Turns intent.yaml into the model's JSON (`to_json()`) and checks it with yanglint |
| `sync.py` | Week 7's sync, now calling `validate()` first. Its Python checks were removed |
| `run_tests.sh` | The course's test runner |
| `tests/` | `good.yaml` and 23 `bad-*.yaml`, each breaking exactly one rule |
| `evidence/tests.txt` | Output of `sh run_tests.sh` |
| `evidence/gate.txt` | `sync.py --dry-run` on a bad intent, with and without credentials |
| `evidence/update.txt` | `--check-update-from`: revision 2 is compatible; a breaking change is flagged |

## How to run (in the yanglab container)

```bash
pyang --strict wic2005-intent.yang && echo CLEAN
python3 validate.py intent.yaml                          # VALID, or INVALID and why
python3 validate.py intent.yaml --emit-json intent.json  # also writes the JSON it checked
sh run_tests.sh
python3 sync.py intent.yaml --dry-run                    # needs the Week 7 API on the apilab network
```

## The model

```
module: wic2005-intent
  +--rw intent
     +--rw student-id-last4    string
     +--rw vlan* [id]
     |  +--rw id      vlan-id
     |  +--rw name    string
     +--rw acl-entry* [description]
        +--rw description    string
        +--rw action         enumeration
        +--rw src            own-prefix
        +--rw dst            own-prefix
        +--rw protocol?      enumeration
        +--rw log?           boolean
        +--rw port?          inet:port-number
```

Every rule from intent.yaml's comments, and where the model enforces it:

| Rule | YANG |
|---|---|
| VLAN ids 2 to 4094 | `typedef vlan-id`: `uint16 { range "2..4094"; }` |
| each VLAN id listed once | `id` is the key of `list vlan`, so a second VLAN 10 is a duplicate instance |
| at least 6 VLANs | `min-elements 6` on `list vlan` |
| VLAN names: 1 to 32 letters, digits, `-` or `_` | `length "1..32"` and `pattern '[A-Za-z0-9_-]+'`, `mandatory true` |
| at least 4 ACL entries | `min-elements 4` on `list acl-entry` |
| every entry has a unique description | `description` is the key of `list acl-entry`: keys are always required and unique |
| ACL order matters (first match wins) | `ordered-by user` |
| addresses only from 10.0.0.0/16, always with a prefix length | `typedef own-prefix`: `inet:ipv4-prefix` (needs `/len`) plus a pattern for `10.0.x.y/16..32` |
| at least one permit and one deny | `must "acl-entry[action = 'permit'] and acl-entry[action = 'deny']"` on `intent` |
| at least one entry with a port | `must "acl-entry/port"` on `intent` |
| a port only on tcp or udp | `must "../protocol = 'tcp' or ../protocol = 'udp'"` on `port`. `protocol` defaults to `any`, so a port with no protocol is rejected too |
| ports 1 to 65535 | `inet:port-number { range "1..65535"; }` (port-number alone allows 0) |
| protocol is tcp, udp, icmp or any; any if not given | `enumeration` with `default "any"` |
| action is permit or deny | `enumeration`, `mandatory true` |

## The gate

`validate.py`'s `to_json()` only translates: `student_id_last4` → `student-id-last4`, `vlans` → `vlan`, `acl` → `acl-entry`, under the top-level `wic2005-intent:intent`. Values are copied as they are, even wrong ones, so the model is what rejects them. Fields that aren't given are left out, so the model's defaults and `mandatory` rules decide.

`sync.py` calls `validate()` before anything else. If the intent doesn't match, it prints yanglint's reason and exits with code 2: no plan, no login, no request. `evidence/gate.txt` shows it stopping at the model even with no credentials set, which proves it never got as far as the API. `load_intent()` no longer checks anything.

## Tests

`sh run_tests.sh` (in `evidence/tests.txt`): `good.yaml` accepted, all 23 bad files rejected, each by the rule it's named after.

| Test | Rule it breaks |
|---|---|
| bad-vlan-1, bad-vlan-4095 | VLAN id range 2..4094 |
| bad-vlan-duplicate | each VLAN listed once |
| bad-five-vlans | at least 6 VLANs |
| bad-vlan-name-33, bad-vlan-name-space, bad-vlan-no-name | VLAN name rules |
| bad-three-acl | at least 4 ACL entries |
| bad-no-description, bad-duplicate-description | unique description on every entry |
| bad-src-outside, bad-dst-outside, bad-src-too-wide | addresses only from 10.0.0.0/16 |
| bad-no-prefix-length | addresses written as prefixes |
| bad-no-permit, bad-no-deny | at least one permit and one deny |
| bad-no-port | at least one entry with a port |
| bad-port-on-icmp, bad-port-no-protocol | a port only on tcp or udp |
| bad-port-0, bad-port-65536 | port 1..65535 |
| bad-protocol-gre | protocol tcp/udp/icmp/any |
| bad-action-allow | action permit/deny |

## The model change (G4)

Revision 2 (2026-12-04) adds one optional leaf, `log` (boolean, default false), to ACL entries. `pyang --check-update-from old/wic2005-intent.yang` says COMPATIBLE: an optional leaf with a default changes nothing for existing data or clients.

The breaking change, in `scratch/` only: narrowing the VLAN range from `2..4094` to `2..1000`. pyang flags it: "the range has been illegally restricted". Both runs are in `evidence/update.txt`.

## Answers

**1. Which rules could you not express in YANG, or only awkwardly? Where should they live instead, and why there?**
"An address inside my block" is only expressed awkwardly: as a regex on the text (`10\.0\.` plus a prefix length of 16 or more), not as real subnet maths. YANG has no "is this prefix inside that prefix" test. Host bits are not caught at all: `10.0.40.5/24` passes my model, because `ipv4-prefix` only checks the format, and checking host bits by regex would need a different pattern for every prefix length. The lab API is stricter: POSTing an ACL entry with `src` `10.0.40.5/24` got `422 Unprocessable Entity` with `"src must be a network in CIDR form, such as 10.0.10.0/24"`, because it parses the prefix as a real network and rejects host bits. Rules like these, which need arithmetic on the values, belong in the code that owns the data, i.e. the API or device (or a canonicalisation step that zeroes host bits before storing). It is the one place every client goes through, so the rule can't be skipped or implemented differently by each client.

**2. Your address rule is about your own block. How would one model, shared by the whole class, express "addresses from the owner's block"?**
Instead of hard-coding `10.0.` in a pattern, the pattern would allow any `10.N.`, and a `must` would compare each address with the owner's ID in the same data. For example, on `src` and `dst`:
`must "starts-with(., concat('10.', number(substring(/wi:intent/wi:student-id-last4, 3, 2)), '.'))"`.
I tested it: with `student-id-last4` "5000", 10.0.x.x passes; changing it to "5007" without changing the addresses is rejected, and changing the addresses to 10.7.x.x makes it valid again. So the model stays the same for everyone and the data says whose block it is.

**3. In Week 7's lab API, which data would be config false if it had a YANG model? Name three things.**
(1) The device inventory (the 200 + NN devices): the API reports it, nobody configures it. (2) The audit log: a record of what happened. (3) The ACL entry ids the server assigns when an entry is POSTed (and the rate-limit and token-expiry status). VLAN 1 would also be system-created, with origin "system" in `<operational>`.

**4. Week 7's API answered a bad VLAN with a 422. If the API validated against your model, what would that answer tell the client that it can't now?**
It would say exactly which rule failed and where, in a standard form: the path of the bad node (`/wic2005-intent:intent/vlan[id='4095']/id`), the YANG statement it broke (`range "2..4094"` in `typedef vlan-id`), and an error message or app tag. RESTCONF errors carry `error-path`, `error-message` and `error-app-tag`. Because the model is published, the client could also have run the same check itself before sending, and every client would agree with the server on what's valid.

**5. Which change in G4 would break your sync.py, or someone else's client — and why didn't yours?**
The breaking change in `scratch/`, narrowing VLAN ids to 2..1000, would break any client whose intent uses a VLAN above 1000: data that was valid yesterday would be rejected today. My revision 2 didn't break anything because it only adds an optional leaf with a default. Old intent files don't mention `log` and are still valid. `sync.py` never reads `log` (its `acl_key()` takes only the Week 7 fields), so it behaves exactly as before.

**6. Your network later gains a measured value for each entry, such as the round-trip time to a server. Is it configuration or state? How is that marked in YANG, and which NMDA datastore would you read it from?**
State: it's measured by the network, not something anyone sets. In YANG it is a leaf with `config false` (shown as `ro` in the tree). You read it from `<operational>`. It can't appear in `<running>` or `<candidate>`, which is exactly what yanglint's `-t config` showed in lab Step 6.

## AI use

I used Claude (Anthropic) as allowed at Level 3. Claude:
- drafted `wic2005-intent.yang`, `to_json()` in `validate.py`, the change to `sync.py` (calling `validate()` and removing the Python checks), and the script that made the bad test files;
- explained each YANG statement and suggested the tests;
- double check the answers in this README.

I ran every command myself in my yanglab container, checked that each bad test is rejected for the right reason, saved the evidence, and edited the answers. 
