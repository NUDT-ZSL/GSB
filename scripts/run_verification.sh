#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT}"

./scripts/build.sh

if [[ ! -f corpus/cases.paf || ! -f corpus/mixed_200mb.paf || "${REGENERATE_CORPUS:-0}" == "1" ]]; then
    python3 tools/generate_corpus.py all --out-dir corpus
fi

python3 scripts/acceptance.py --report reports/acceptance_report.json "$@"
