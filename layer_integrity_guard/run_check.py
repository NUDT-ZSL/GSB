#!/usr/bin/env python3
"""Run layer verification and admission adjudication.

Examples:
  python3 run_check.py case --case-dir generated_data/seed-20261206 \
      --output outputs/case_report.json
  python3 run_check.py --case-dir generated_data/seed-20261206 \
      --output outputs/case_report.json

  python3 run_check.py verify \
      --manifest generated_data/seed-20261206/manifest.json \
      --cache generated_data/seed-20261206/terminals/T01_SILENT_CORRUPT/cache_state.json \
      --history generated_data/seed-20261206/history.json \
      --event generated_data/seed-20261206/classroom_event.json \
      --output outputs/t01_report.json
"""

from layer_guard.cli import main


if __name__ == "__main__":
    raise SystemExit(main())
