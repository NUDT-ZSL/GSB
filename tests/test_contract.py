#!/usr/bin/env python3
"""Fast contract test for the delivered gsb-ledger binary.

Runs every boundary fixture under all built-in chunking schemes and compares
each decision/account against the independent Python whole-block reference.
The full corpus matrix and performance gates live in
`tools/verify_matrix.py` (invoked by `scripts/run_verification.sh`).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import gsb_reference as ref  # noqa: E402


def find_binary() -> Path:
    env = os.environ.get("GSB_LEDGER_BIN")
    if env and Path(env).exists():
        return Path(env)
    binary = ROOT / "target" / "release" / "gsb-ledger"
    if binary.exists():
        return binary
    print("release binary missing; running build.sh ...", file=sys.stderr)
    subprocess.run(["bash", str(ROOT / "build.sh")], check=True, cwd=ROOT)
    if not binary.exists():
        raise SystemExit("build did not produce target/release/gsb-ledger")
    return binary


def run(binary: Path, input_path: Path, policy: Path, scheme: str, work: Path):
    work.mkdir(parents=True, exist_ok=True)
    dec = work / f"{scheme}.jsonl"
    acc = work / f"{scheme}.json"
    met = work / f"{scheme}.metrics.json"
    proc = subprocess.run(
        [str(binary), "run", "--input", str(input_path), "--policy", str(policy),
         "--scheme", scheme, "--decisions", str(dec), "--account", str(acc), "--metrics", str(met)],
        capture_output=True, text=True,
    )
    if proc.returncode != 0:
        raise AssertionError(f"{input_path.name}/{scheme} failed: {proc.stderr[-2000:]}")
    return ref.load_jsonl(dec), json.loads(acc.read_text()), json.loads(met.read_text())


def main() -> int:
    binary = find_binary()
    boundary = ROOT / "artifacts" / "verification" / "boundary"
    policy = boundary / "policy.conf"
    fixtures = [
        "empty.tsv",
        "single.tsv",
        "all_duplicates.tsv",
        "layer_boundary.tsv",
        "boundary.tsv",
    ]
    schemes = ["whole", "byte", "half", "middle", "weight", "burst", "fixed"]
    work = Path("/tmp/gsb-contract-test")
    total_diffs = 0
    for fixture in fixtures:
        input_path = boundary / fixture
        if not input_path.exists():
            continue
        data = input_path.read_bytes()
        pol = ref.load_policy(policy)
        ref_dec, ref_acc = ref.adjudicate_bytes(data, pol)
        for scheme in schemes:
            k_dec, k_acc, _metrics = run(binary, input_path, policy, scheme, work / fixture / scheme)
            d1 = ref.compare_decisions(k_dec, ref_dec, fixture, scheme)
            d2 = ref.compare_accounts(k_acc, ref_acc)
            total_diffs += len(d1) + len(d2)
            status = "OK" if not d1 and not d2 else "MISMATCH"
            print(f"[{status}] {fixture:22s} {scheme:12s} records={len(k_dec)} "
                  f"accepted={k_acc['accepted']} diffs={len(d1) + len(d2)}")
            if d1:
                print(json.dumps(d1[:2], ensure_ascii=False, indent=2)[:1500])
            if d2:
                print(json.dumps(d2[:2], ensure_ascii=False, indent=2)[:1500])
    if total_diffs:
        print(f"CONTRACT FAIL: {total_diffs} diffs")
        return 1
    print("CONTRACT PASS: every boundary fixture matches the whole-block reference under all schemes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
