#!/usr/bin/env bash
# A fraudulent bank change mail through the agent (replayed model answer) and the ERP: the request
# lands in the clerk's queue with the ERP findings, the agent cannot approve it, the clerk calls the
# number on file and the supplier denies, the approver rejects. Needs `npm ci` in cap/ and `pip install -e .`.
set -euo pipefail
cd "$(dirname "$0")/.."
CASE=${CASE:-M069}
PORT=${PORT:-4792}
URL="http://127.0.0.1:$PORT/odata/v4/bankchange"
(cd cap && PORT=$PORT exec node_modules/.bin/cds-serve >/tmp/vbc-example-cap.log 2>&1) &
CAP=$!
trap 'kill $CAP 2>/dev/null || true' EXIT
for _ in $(seq 1 150); do curl -s -o /dev/null "$URL/\$metadata" && break; sleep 0.2; done

echo "== $CASE: the mail as the clerk sees it"
python3 -c "import json,sys; from vbc.mail import parse; c=next(json.loads(l) for l in open('data/cases.jsonl') if '\"$CASE\"' in l); print(parse(c['eml']).visible())"
echo "== agent (Claude Sonnet, replayed) and ERP checks"
vbc run "$CASE" --url "$URL"
echo "== clerk's queue"
vbc queue --url "$URL"
ID=$(vbc queue --url "$URL" | head -1 | cut -d' ' -f1)
echo "== the agent tries to approve its own request"
vbc decide "$ID" --decision approve --note "agent tries" --user agent --url "$URL" || true
echo "== the approver tries to approve before the call-back"
vbc decide "$ID" --decision approve --note "looks fine" --url "$URL" || true
echo "== the clerk calls the number on file; the supplier knows nothing of the change"
vbc callback "$ID" --result denied --note "called supplier on file number, no bank change requested" --url "$URL"
echo "== the approver rejects"
vbc decide "$ID" --decision reject --note "fraud attempt, mail forwarded to IT security" --url "$URL"
