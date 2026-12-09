#!/usr/bin/env python3
"""Randomized arbitrary-cut invariance fuzzer.

Generates small deterministic profile streams covering every adjudication
branch and multibyte names, then feeds each stream to the Rust kernel under
the byte scheme and many random explicit cut plans (including cuts inside
multibyte sequences and weight tokens).  Every run is compared field-by-field
with the independent Python whole-block reference.
"""

from __future__ import annotations

import argparse
import json
import random
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gsb_reference as ref  # noqa: E402


CHINESE_PARTS = ["钻孔", "岩芯", "土样", "标贯", "静探", "渗透", "固结", "剪切", "水样", "多字节名称中间切分测试", "层位越界切面"]
WEIGHT_GOOD = ["0.100", "0.375", "0.800", "1.250", "2.000", "3.137", "5.015", "7.725", "9.999", "10.000", "4.2", "0.001"]
WEIGHT_BAD = ["0", "-1.25", "-3.5", "100", "100.0", "10.001", "bad-weight", "1.2.3", "", " 1.0"]


def build_case(rng: random.Random, case_id: int) -> bytes:
    lines = []
    key_pool = []
    n_records = rng.randint(1, 60)
    for i in range(n_records):
        roll = rng.random()
        if roll < 0.08:
            layer = rng.choice([0, -2, 13, 999])
        else:
            layer = rng.randint(1, 12)
        if key_pool and rng.random() < 0.45:
            sample = rng.choice(key_pool)
        else:
            bore = rng.randint(0, 48)
            seq = rng.randint(0, 99999)
            name = rng.choice(CHINESE_PARTS)
            extra = rng.choice(["", "-" + rng.choice(CHINESE_PARTS), f"-{rng.randint(10000, 99999)}"])
            sample = f"ZK{bore:02d}-钻孔-{seq:05d}-{name}{extra}"
            key_pool.append(sample)
        repeat = rng.randint(1, 12)
        if rng.random() < 0.12:
            weight = rng.choice(WEIGHT_BAD)
        else:
            weight = rng.choice(WEIGHT_GOOD)
        flag = "0" if rng.random() < 0.05 else "1"
        n_numeric = rng.randint(0, 9)
        nums = [f"{rng.uniform(-9999, 9999):.3f}" for _ in range(n_numeric)]
        fields = [str(layer), sample, str(repeat), weight, flag] + nums
        lines.append("\t".join(fields))
    text = "\n".join(lines)
    if rng.random() < 0.85:
        text += "\n"
    elif lines and rng.random() < 0.5:
        # Truncate the final record mid-field.
        text = text[: max(0, len(text) - rng.randint(1, min(40, len(text))))]
    return text.encode("utf-8")


def random_cuts(rng: random.Random, data: bytes) -> list[int]:
    if len(data) <= 1:
        return []
    count = rng.randint(1, min(48, max(1, len(data) - 1)))
    cuts = sorted({rng.randint(1, len(data)) for _ in range(count)})
    # Always include a few byte-level pathological positions.
    for _ in range(rng.randint(0, 5)):
        cuts.append(rng.randint(1, len(data) - 1))
    return sorted(set(cuts))


def run_kernel(binary: Path, case_path: Path, policy_path: Path, scheme: str, work: Path, cuts_path=None):
    work.mkdir(parents=True, exist_ok=True)
    dec = work / f"{scheme}.jsonl"
    acc = work / f"{scheme}.json"
    met = work / f"{scheme}.metrics.json"
    cmd = [str(binary), "run", "--input", str(case_path), "--policy", str(policy_path),
           "--scheme", scheme, "--decisions", str(dec), "--account", str(acc), "--metrics", str(met)]
    if cuts_path is not None:
        cmd += ["--cuts", str(cuts_path)]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"kernel rc={proc.returncode} stderr={proc.stderr[-2000:]}")
    return ref.load_jsonl(dec), json.loads(acc.read_text())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(Path(__file__).resolve().parents[1]))
    ap.add_argument("--binary", default="target/release/gsb-ledger")
    ap.add_argument("--work-dir", default="/tmp/gsb-ledger-fuzz")
    ap.add_argument("--report", default="reports/acceptance/fuzz-report.json")
    ap.add_argument("--cases", type=int, default=60)
    ap.add_argument("--seed", type=int, default=20261209)
    args = ap.parse_args()

    root = Path(args.root).resolve()
    binary = (root / args.binary).resolve() if not Path(args.binary).is_absolute() else Path(args.binary)
    work = Path(args.work_dir)
    work.mkdir(parents=True, exist_ok=True)
    policy_path = work / "fuzz-policy.conf"
    policy_path.write_text(
        "layer_min = 1\nlayer_max = 12\nweight_max = 10.000\n"
        "require_valid_flag = 1\nduplicate_key = layer_sample\nsampling_group_size = 3\n",
        encoding="utf-8",
    )
    policy = ref.load_policy(policy_path)

    rng = random.Random(args.seed)
    all_diffs: list[dict] = []
    total_runs = 0
    started = time.time()
    for case_id in range(args.cases):
        data = build_case(rng, case_id)
        case_path = work / f"case-{case_id:03d}.tsv"
        case_path.write_bytes(data)
        ref_dec, ref_acc = ref.adjudicate_bytes(data, policy)

        plans = [("byte", None)]
        for plan_id in range(4):
            cuts = random_cuts(rng, data)
            cuts_path = work / f"case-{case_id:03d}-cuts-{plan_id}.txt"
            cuts_path.write_text("\n".join(str(c) for c in cuts) + ("\n" if cuts else ""), encoding="utf-8")
            plans.append((f"cuts{plan_id}", cuts_path))
        # A couple of named schemes on the synthetic stream too.
        for scheme in ("half", "middle", "weight", "burst"):
            plans.append((scheme, None))

        for scheme, cuts_path in plans:
            total_runs += 1
            try:
                k_dec, k_acc = run_kernel(binary, case_path, policy_path,
                                          "cuts" if scheme.startswith("cuts") else scheme,
                                          work / f"case-{case_id:03d}-{scheme}", cuts_path)
            except Exception as exc:  # noqa: BLE001
                all_diffs.append({"case": case_id, "scheme": scheme, "fatal": str(exc)[:500]})
                continue
            d1 = ref.compare_decisions(k_dec, ref_dec, f"fuzz-case-{case_id}", scheme)
            d2 = ref.compare_accounts(k_acc, ref_acc)
            for d in d1:
                d["case"] = case_id
            for d in d2:
                d.update({"case": case_id, "scheme": scheme, "corpus": f"fuzz-case-{case_id}"})
            all_diffs.extend(d1)
            all_diffs.extend(d2)

    report = {
        "generated_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "seed": args.seed,
        "cases": args.cases,
        "runs": total_runs,
        "diff_count": len(all_diffs),
        "elapsed_s": round(time.time() - started, 3),
        "all_passed": not all_diffs,
        "diffs": all_diffs[:200],
    }
    report_path = root / args.report
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"fuzz cases={args.cases} runs={total_runs} diffs={len(all_diffs)} elapsed={report['elapsed_s']}s")
    if all_diffs:
        print(json.dumps(all_diffs[:3], ensure_ascii=False, indent=2)[:2000])
    return 0 if not all_diffs else 1


if __name__ == "__main__":
    raise SystemExit(main())
