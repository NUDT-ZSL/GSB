"""Convenience entry point for fixture truth verification."""

from patrol_hint.reference import verify_reference
import json
import sys


if __name__ == "__main__":
    result = verify_reference(sys.argv[1] if len(sys.argv) > 1 else "levels/seed_42")
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    raise SystemExit(0 if result["ok"] else 1)
