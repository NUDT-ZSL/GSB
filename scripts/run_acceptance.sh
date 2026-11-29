#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

mkdir -p out

python3 -m camp_teaching generate-sample > out/generate.json
python3 -m camp_teaching validate \
  --project data/camp_teaching_project.json > out/validate.json
python3 -m camp_teaching frames \
  --project data/camp_teaching_project.json > out/frames.json
python3 -m camp_teaching evaluate \
  --project data/camp_teaching_project.json > out/full_result.json
python3 -m camp_teaching incremental \
  --project data/camp_teaching_project.json \
  --revision data/camp_teaching_revisions.json \
  --base-result out/full_result.json > out/incremental.json
python3 -m camp_teaching verify \
  --project data/camp_teaching_project.json \
  --revision data/camp_teaching_revisions.json > out/verify.json

python3 - <<'PY'
import json

with open("out/verify.json", "r", encoding="utf-8") as handle:
    result = json.load(handle)
if not result.get("consistent"):
    raise SystemExit("incremental/full verification failed")
print("verification: consistent")
PY

python3 -m unittest discover -v
