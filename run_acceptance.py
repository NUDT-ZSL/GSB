#!/usr/bin/env python3
from __future__ import annotations

from landscape_texture.acceptance import run_acceptance


if __name__ == "__main__":
    report = run_acceptance("outputs/acceptance")
    raise SystemExit(0 if report["passed"] else 1)
