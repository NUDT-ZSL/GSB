#!/usr/bin/env python3
"""Regenerate the fixed-seed synthetic benchmark data under the repo root."""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from bone_assembly.synth import generate_all  # noqa: E402


def main() -> int:
    root = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else REPO_ROOT
    info = generate_all(root)
    print(json.dumps(info, ensure_ascii=False, indent=2))
    print(f"[generate_data] fixtures written under {root / 'data'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
