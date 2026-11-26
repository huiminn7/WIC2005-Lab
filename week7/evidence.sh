#!/usr/bin/env bash
# Week 7 assignment, E3: make one evidence file. Runs INSIDE the client container.
# Called by evidence.ps1 (on the laptop), which restarts the API fresh first:
#   bash evidence.sh dry-run | apply | second-run | expiry
# Credentials come from the environment (LAB_USERNAME, LAB_PASSWORD), never from this file.
set -u
MODE="${1:?usage: bash evidence.sh dry-run|apply|second-run|expiry}"
API="${LAB_API_URL:-http://api:8000}"
U="$API/api/v1"
J='Content-Type: application/json'
: "${LAB_USERNAME:?set LAB_USERNAME first}" "${LAB_PASSWORD:?set LAB_PASSWORD first}"
mkdir -p evidence
OUT="evidence/$MODE.txt"

# Wait until the (re)started API answers.
for i in $(seq 30); do curl -s -o /dev/null "$API/api/v1/" && break; sleep 1; done

token() {  # log in and print a fresh token (kept in memory only)
  curl -s --retry 5 -X POST "$U/auth/token" -H "$J" \
    -d "{\"username\": \"$LAB_USERNAME\", \"password\": \"$LAB_PASSWORD\"}" |
    python3 -c 'import json,sys; print(json.load(sys.stdin)["token"])'
}
writes() { curl -s "$U/lab/audit" | python3 -c 'import json,sys; print(json.load(sys.stdin)["writes"])'; }
show_state() {
  local T; T=$(token)
  echo '--- GET /api/v1/vlans'
  curl -s --retry 5 "$U/vlans" -H "Authorization: Bearer $T"
  echo '--- GET /api/v1/acl/entries'
  curl -s --retry 5 "$U/acl/entries" -H "Authorization: Bearer $T"
}

{
  echo "=== $MODE — $(date '+%Y-%m-%d %H:%M:%S')"
  case "$MODE" in
    dry-run)
      echo '$ python3 sync.py intent.yaml --dry-run'
      python3 sync.py intent.yaml --dry-run
      echo '--- audit after the dry run (must show 0 writes)'
      curl -s "$U/lab/audit"
      ;;
    apply)
      echo '--- chaos on'
      curl -s -X PUT "$U/lab/chaos" -H "$J" -d '{"lose_responses": 0.3, "errors_503": 0.2}'
      echo '$ python3 sync.py intent.yaml'
      python3 sync.py intent.yaml
      echo '--- audit (every change the server applied)'
      curl -s "$U/lab/audit"
      show_state
      ;;
    second-run)
      echo '--- chaos still on:'
      curl -s "$U/lab/chaos"
      echo "--- audit writes before: $(writes)"
      echo '$ python3 sync.py intent.yaml'
      python3 sync.py intent.yaml
      echo "--- audit writes after: $(writes)   (same number = no new writes)"
      ;;
    expiry)
      echo '--- API started with --token-ttl 3 --rate 2'
      echo '$ python3 sync.py intent.yaml'
      python3 sync.py intent.yaml
      echo '--- audit'
      curl -s "$U/lab/audit"
      ;;
    *) echo "unknown mode: $MODE"; exit 2 ;;
  esac
} 2>&1 | tee "$OUT"
echo ">>> saved $OUT"
