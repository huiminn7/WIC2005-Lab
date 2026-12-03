#!/usr/bin/env python3
"""Check an intent file against wic2005-intent.yang, with yanglint, before anything touches the network.

    python3 validate.py intent.yaml                     # exit 0 if valid, 1 if not
    python3 validate.py intent.yaml --emit-json x.json  # also write the JSON that was checked

The RULES live in your YANG module, not here. This script only translates intent.yaml into the
JSON encoding of your model (RFC 7951) and asks yanglint. Keep it that way: a rule checked in
Python instead of YANG doesn't count.

Run it in the yanglab container (pip install pyyaml).
"""
import argparse
import json
import pathlib
import subprocess
import sys
import tempfile

import yaml

HERE = pathlib.Path(__file__).resolve().parent
MODULE = HERE / "wic2005-intent.yang"

def copy_fields(item):
    """Copy one YAML mapping (a VLAN or an ACL entry) across, values unchanged.

    The field names in intent.yaml are already the leaf names in the model, so nothing is
    renamed. A field that isn't given (or is null) is left out, so YANG's defaults and
    mandatory rules decide. Unknown fields are kept, so the model rejects them instead of
    Python silently dropping them."""
    if not isinstance(item, dict):
        return item                      # not a mapping: pass it on, yanglint will reject it
    return {k: v for k, v in item.items() if v is not None}


def to_json(intent):
    """intent.yaml's structure -> RFC 7951 JSON for your module.

    Copy the values across as they are, even wrong ones: a VLAN 4095 in the YAML must reach
    yanglint as 4095, so that your model is what rejects it.
    """
    body = {}                            # the contents of the top-level container "intent"
    if intent.get("student_id_last4") is not None:
        body["student-id-last4"] = intent["student_id_last4"]   # YAML key uses _, YANG uses -
    vlans = intent.get("vlans") or []    # YAML "vlans" -> YANG list "vlan"
    if vlans:
        body["vlan"] = [copy_fields(v) for v in vlans]
    acl = intent.get("acl") or []        # YAML "acl" -> YANG list "acl-entry" (order kept)
    if acl:
        body["acl-entry"] = [copy_fields(e) for e in acl]
    return {"wic2005-intent:intent": body}


def validate(path, emit=None):
    """(ok, message). Writes the JSON to `emit` first, valid or not, when asked to."""
    try:
        intent = yaml.safe_load(pathlib.Path(path).read_text()) or {}
    except (OSError, yaml.YAMLError) as e:
        return False, f"can't read {path}: {e}"
    if not isinstance(intent, dict):
        return False, f"{path} isn't a YAML mapping"
    data = json.dumps(to_json(intent), indent=2)
    if emit:
        pathlib.Path(emit).write_text(data + "\n")
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        f.write(data)
    try:
        p = subprocess.run(["yanglint", "-t", "config", str(MODULE), f.name], capture_output=True, text=True)
    finally:
        pathlib.Path(f.name).unlink()
    lines = [line for line in (p.stdout + p.stderr).splitlines() if not line.startswith("YANGLINT[E]")]
    return p.returncode == 0, "\n".join(lines).strip()


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("intent")
    ap.add_argument("--emit-json", metavar="FILE")
    a = ap.parse_args()
    ok, msg = validate(a.intent, a.emit_json)
    if ok:
        print(f"VALID: {a.intent} matches {MODULE.name}")
        return 0
    print(f"INVALID: {a.intent}")
    print(msg)
    return 1


if __name__ == "__main__":
    sys.exit(main())
