from __future__ import annotations

import argparse
import json
from typing import Sequence

from dental_morph.storage import query_site_evidence


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Query SQLite evidence for a dental design region.")
    parser.add_argument("--db", default="output/dental_analysis.sqlite3")
    parser.add_argument("--site-id", required=True, help="for example site_25")
    arguments = parser.parse_args(argv)
    payload = query_site_evidence(arguments.db, arguments.site_id)
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if payload["recommendations"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
