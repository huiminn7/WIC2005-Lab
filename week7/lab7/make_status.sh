#!/usr/bin/env bash
# Rebuild lab7/status.txt in one go (Step 2). Run in the client, credentials from the environment:
#   export LAB_USERNAME=... LAB_PASSWORD=... VIEWER_PASSWORD=...; bash lab7/make_status.sh
U=http://api:8000/api/v1; J='Content-Type: application/json'
login() { curl -s -X POST $U/auth/token -H "$J" -d "{\"username\":\"$1\",\"password\":\"$2\"}" | python3 -c 'import json,sys; print(json.load(sys.stdin)["token"])'; }
: "${LAB_USERNAME:?export LAB_USERNAME first}" "${LAB_PASSWORD:?export LAB_PASSWORD first}" "${VIEWER_PASSWORD:?export VIEWER_PASSWORD first}"
TOKEN=$(login "$LAB_USERNAME" "$LAB_PASSWORD"); A="Authorization: Bearer $TOKEN"
VTOKEN=$(login viewer "$VIEWER_PASSWORD")
OUT=lab7/status.txt; : > $OUT
step() { echo "### $1" >> $OUT; echo "\$ $2" >> $OUT; eval "$2" >> $OUT; echo >> $OUT; sleep 0.3; }
step "404: GET /vlans/77"                 'curl -si "$U/vlans/77" -H "$A"'
step "405: POST to /vlans/10"             "curl -si -X POST \"\$U/vlans/10\" -H \"\$A\" -H \"\$J\" -d '{\"name\": \"x\"}'"
step "400: broken JSON"                   "curl -si -X POST \"\$U/vlans\" -H \"\$A\" -H \"\$J\" -d '{\"id\": 30, \"name\": guest}'"
step "422: PUT VLAN 5000"                 "curl -si -X PUT \"\$U/vlans/5000\" -H \"\$A\" -H \"\$J\" -d '{\"name\": \"big\"}'"
step "409: POST VLAN 10, which exists"    "curl -si -X POST \"\$U/vlans\" -H \"\$A\" -H \"\$J\" -d '{\"id\": 10, \"name\": \"users\"}'"
step "403: viewer tries PUT VLAN 30"      "curl -si -X PUT \"\$U/vlans/30\" -H \"Authorization: Bearer \$VTOKEN\" -H \"\$J\" -d '{\"name\": \"guests\"}'"
sleep 1
echo "### 429: ten GETs in a row (limit 5 a second)" >> $OUT
for i in $(seq 10); do curl -s -o /dev/null -w "%{http_code} " "$U/vlans" -H "$A"; done >> $OUT; echo >> $OUT
grep -E '^###|^HTTP|^[0-9]{3} ' $OUT
