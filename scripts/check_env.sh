#!/usr/bin/env bash
# Verify the Python 3 + stdlib-only runtime (no third-party packages).
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

PYTHON="${PYTHON:-python3}"
"$PYTHON" - <<'PY'
import sys
import sqlite3

print(f"python  : {sys.version.split()[0]} at {sys.executable}")
print(f"sqlite  : {sqlite3.sqlite_version}")
assert sys.version_info >= (3, 9), "Python 3.9 or newer is required"
import json  # noqa: F401
import random  # noqa: F401
import argparse  # noqa: F401
import unittest  # noqa: F401
import hashlib  # noqa: F401
import sqlite3  # noqa: F401
print("stdlib  : sqlite3/json/random/argparse/unittest/hashlib available")
print("environment OK (third-party packages not required)")
PY
