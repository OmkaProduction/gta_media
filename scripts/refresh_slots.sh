#!/usr/bin/env bash
# Pulls posting times that other runs took since this run's checkout into state/processed.json,
# so two runs that publish close together never put two clips on the same time.
set -uo pipefail
f=state/processed.json
git fetch -q origin "${GITHUB_REF_NAME}" || { echo "could not fetch latest state"; exit 0; }
git show "FETCH_HEAD:$f" > /tmp/latest.json 2>/dev/null || exit 0
python3 - "$f" /tmp/latest.json <<'PY'
import json, sys
load = lambda p: json.loads(open(p, encoding="utf-8").read() or "{}")
ours, latest = load(sys.argv[1]), load(sys.argv[2])
taken = {k: v for k, v in latest.items() if k.startswith("slot:") and k not in ours}
ours.update(taken)
open(sys.argv[1], "w", encoding="utf-8").write(json.dumps(ours, indent=2, sort_keys=True) + "\n")
print(f"{len(taken)} posting times taken by other runs")
PY
