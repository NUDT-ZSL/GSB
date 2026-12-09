#!/usr/bin/env python3
"""Full acceptance matrix for the GSB split-invariant ledger kernel.

For every corpus listed in artifacts/verification/manifest.json and every
chunking scheme this driver:
  1. runs the delivered Rust binary (`gsb-ledger run`),
  2. computes the independent Python whole-block reference once per corpus,
  3. compares every decision field and the full cumulative account,
  4. enforces throughput / block-latency / RSS limits,
  5. checks incremental snapshots against prefix references,
  6. self-tests the requirement-7 diff-list builder.

Writes reports/acceptance/acceptance-report.json, diff-list.json and
metrics-summary.json.  Exit code is non-zero if any check fails.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gsb_reference as ref  # noqa: E402


ALL_SCHEMES = ["whole", "byte", "half", "middle", "weight", "burst"]
QUICK_SCHEMES = ["whole", "byte", "middle", "weight"]

THROUGHPUT_MIN_MIB_S = 8.0
P95_MAX_MS = 30.0
MAX_BLOCK_MS = 120.0
RSS_FACTOR_MAX = 2.0
RSS_GROWTH_MAX = 1.5  # (rss_scaled - rss_base) / rss_base <= 1.5


class CheckRecorder:
    def __init__(self):
        self.checks: list[dict] = []

    def record(self, check_id: str, name: str, passed: bool, detail: str = "", **extra):
        entry = {
            "id": check_id,
            "name": name,
            "passed": bool(passed),
            "detail": detail,
        }
        entry.update(extra)
        self.checks.append(entry)
        flag = "PASS" if passed else "FAIL"
        print(f"[{flag}] {check_id} {name} {detail}")
        return passed

    @property
    def all_passed(self) -> bool:
        return all(c["passed"] for c in self.checks)


def run_kernel(binary: Path, input_path: Path, policy: Path, scheme: str, work: Path, extra=None):
    work.mkdir(parents=True, exist_ok=True)
    decisions = work / f"{scheme}.decisions.jsonl"
    account = work / f"{scheme}.account.json"
    metrics = work / f"{scheme}.metrics.json"
    cmd = [
        str(binary), "run",
        "--input", str(input_path),
        "--policy", str(policy),
        "--scheme", scheme,
        "--decisions", str(decisions),
        "--account", str(account),
        "--metrics", str(metrics),
    ]
    if extra:
        cmd.extend(extra)
    started = time.perf_counter()
    proc = subprocess.run(cmd, capture_output=True, text=True)
    wall_s = time.perf_counter() - started
    if proc.returncode != 0:
        raise RuntimeError(
            f"kernel failed for {input_path.name} scheme={scheme} rc={proc.returncode}\n"
            f"stdout={proc.stdout[-2000:]}\nstderr={proc.stderr[-4000:]}"
        )
    summary = json.loads(proc.stdout.strip().splitlines()[-1])
    metrics_doc = json.loads(metrics.read_text(encoding="utf-8"))
    account_doc = json.loads(account.read_text(encoding="utf-8"))
    decisions_rows = ref.load_jsonl(decisions)
    return {
        "summary": summary,
        "metrics": metrics_doc,
        "account": account_doc,
        "decisions": decisions_rows,
        "wall_s": wall_s,
    }


def check_snapshots(root: Path, corp: dict, binary: Path, work: Path, rec: CheckRecorder, diffs: list):
    """Requirement 6: incremental snapshots match complete-record prefixes."""
    name = corp["name"]
    input_path = root / corp["input"]
    policy_path = root / corp["policy"]
    snap_path = work / "snapshots.jsonl"
    run = run_kernel(
        binary, input_path, policy_path, "byte", work / "snap",
        extra=["--snapshots-out", str(snap_path), "--snapshot-every-bytes", "1048576"],
    )
    if not snap_path.exists():
        rec.record(f"snapshot:{name}", "incremental snapshots emitted", False, "no snapshot file")
        return
    policy = ref.load_policy(policy_path)
    data = input_path.read_bytes()
    snap_rows = [json.loads(line) for line in snap_path.read_text().splitlines() if line.strip()]
    mismatches = 0
    examples = []
    for snap in snap_rows:
        b = int(snap["bytes_seen"])
        _prefix_decisions, expected_account = ref.adjudicate_bytes(
            data[:b], policy, include_tail=False
        )
        checks = [
            ("accepted", snap.get("accepted"), expected_account["accepted"]),
            ("rejected", snap.get("rejected"), expected_account["rejected"]),
            ("complete_records", snap.get("complete_records"), expected_account["complete_records"]),
            ("key_count", snap.get("accepted_key_count"), expected_account["accepted_sample_count"]),
        ]
        for field, got, want in checks:
            if got != want:
                mismatches += 1
                if len(examples) < 5:
                    examples.append({"bytes_seen": b, "field": field, "got": got, "want": want})
        if snap.get("accepted_by_layer") != expected_account["accepted_by_layer"]:
            mismatches += 1
        if snap.get("accepted_by_sampling_layer") != expected_account["accepted_by_sampling_layer"]:
            mismatches += 1
    rec.record(
        f"snapshot:{name}",
        f"incremental prefix snapshots ({len(snap_rows)} milestones)",
        mismatches == 0,
        f"mismatches={mismatches} examples={examples[:2]}",
        snapshot_count=len(snap_rows),
        mismatches=mismatches,
    )
    diffs.extend(
        [{"corpus": name, "scheme": "snapshot", **e} for e in examples]
    )
    return run


def diff_self_test(rec: CheckRecorder, work: Path):
    """Prove the requirement-7 diff list locates injected discrepancies."""
    boundary_byte = work / "boundary" / "byte" / "byte.decisions.jsonl"
    rows = ref.load_jsonl(boundary_byte) if boundary_byte.exists() else None
    if rows is None:
        rec.record("diff-selftest", "diff list builder self-test", False, "missing boundary run")
        return
    mutated = json.loads(json.dumps(rows))
    mutated[0]["category"] = "duplicate_number"
    mutated[0]["verdict"] = "rejected"
    ref_rows = rows
    diffs = ref.compare_decisions(mutated, ref_rows, "self-test", "mutation")
    required_keys = {"corpus", "layer", "block_position", "direction", "reference_value", "kernel_value", "byte_start"}
    ok = len(diffs) >= 1 and all(required_keys.issubset(d.keys()) for d in diffs)
    rec.record(
        "diff-selftest",
        "diff list captures injected mismatch with layer/block/direction/reference",
        ok,
        f"diffs={len(diffs)} fields={sorted(diffs[0].keys()) if diffs else []}",
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(Path(__file__).resolve().parents[1]))
    ap.add_argument("--manifest", default="artifacts/verification/manifest.json")
    ap.add_argument("--binary", default="target/release/gsb-ledger")
    ap.add_argument("--work-dir", default="/tmp/gsb-ledger-verify")
    ap.add_argument("--report-dir", default="reports/acceptance")
    ap.add_argument("--quick", action="store_true")
    args = ap.parse_args()

    root = Path(args.root).resolve()
    binary = (root / args.binary).resolve() if not Path(args.binary).is_absolute() else Path(args.binary)
    work = Path(args.work_dir)
    report_dir = root / args.report_dir
    report_dir.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)

    manifest = json.loads((root / args.manifest).read_text(encoding="utf-8"))
    corpora = manifest["corpora"]
    schemes = QUICK_SCHEMES if args.quick else ALL_SCHEMES

    rec = CheckRecorder()
    all_diffs: list[dict] = []
    metrics_summary: dict[str, dict] = {}
    run_accounts: dict[str, dict] = {}

    rec.record(
        "environment",
        "verification environment",
        binary.exists(),
        f"python={platform.python_version()} platform={platform.platform()} binary={binary} exists={binary.exists()}",
        binary_sha256=_sha256(binary) if binary.exists() else None,
    )
    if not binary.exists():
        print("ERROR: release binary missing; run `cargo build --release` first", file=sys.stderr)
        return 2

    for corp in corpora:
        name = corp["name"]
        input_path = root / corp["input"]
        policy_path = root / corp["policy"]
        cwork = work / name
        cwork.mkdir(parents=True, exist_ok=True)

        if not input_path.exists():
            rec.record(f"corpus:{name}", "corpus present", False, str(input_path))
            continue

        policy = ref.load_policy(policy_path)
        data = input_path.read_bytes()
        ref_decisions, ref_account = ref.adjudicate_bytes(data, policy)
        (cwork / "reference.account.json").write_text(
            json.dumps(ref_account, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        if len(data) == corp.get("bytes", len(data)):
            pass
        else:
            rec.record(
                f"manifest-bytes:{name}",
                "manifest byte size matches file",
                False,
                f"manifest={corp.get('bytes')} actual={len(data)}",
            )

        for scheme in schemes:
            try:
                run = run_kernel(binary, input_path, policy_path, scheme, cwork / scheme)
            except Exception as exc:  # noqa: BLE001
                rec.record(f"run:{name}:{scheme}", "kernel run", False, str(exc)[:500])
                all_diffs.append({"corpus": name, "scheme": scheme, "field": "<run>", "detail": str(exc)[:500]})
                continue

            key = f"{name}:{scheme}"
            metrics_summary[key] = run["metrics"]
            run_accounts[key] = run["account"]

            decision_diffs = ref.compare_decisions(run["decisions"], ref_decisions, name, scheme)
            account_diffs = ref.compare_accounts(run["account"], ref_account)
            all_diffs.extend(decision_diffs)
            all_diffs.extend(
                [{"corpus": name, "scheme": scheme, **d} for d in account_diffs]
            )
            ok = not decision_diffs and not account_diffs
            rec.record(
                f"consistency:{name}:{scheme}",
                "decisions+account match independent whole-block reference",
                ok,
                f"records={len(run['decisions'])} decision_diffs={len(decision_diffs)} account_diffs={len(account_diffs)} "
                f"throughput={run['metrics'].get('throughput_mib_s'):.3f}MiB/s "
                f"p95ms={run['metrics'].get('block_latency', {}).get('p95_ms')} maxms={run['metrics'].get('block_latency', {}).get('max_ms')} "
                f"rss_kb={run['metrics'].get('peak_rss_kb')}",
                records=len(run["decisions"]),
                decision_diffs=len(decision_diffs),
                account_diffs=len(account_diffs),
            )

        # Requirement 6 incremental snapshots (heavier corpora only to keep
        # runtime bounded; boundary prefixes are covered by cut fuzzing).
        if name in ("standard", "truncated", "adverse") and not args.quick:
            check_snapshots(root, corp, binary, cwork, rec, all_diffs)

    # ---- Performance gates (requirement 2: byte throughput) ----
    std_byte = metrics_summary.get("standard:byte")
    if std_byte:
        tp = float(std_byte.get("throughput_mib_s", 0.0))
        rec.record(
            "perf:byte-throughput-standard",
            f"byte-scheme throughput >= {THROUGHPUT_MIN_MIB_S} MiB/s",
            tp >= THROUGHPUT_MIN_MIB_S,
            f"measured={tp:.6f} MiB/s elapsed_ns={std_byte.get('elapsed_ns')}",
            throughput_mib_s=tp,
            threshold_mib_s=THROUGHPUT_MIN_MIB_S,
        )

    # ---- Latency gates (requirement 3: adverse cuts) ----
    for scheme_key, label in [("adverse:middle", "record-middle cut"), ("adverse:weight", "weight-field cut")]:
        m = metrics_summary.get(scheme_key)
        if m:
            bl = m.get("block_latency", {})
            p95 = float(bl.get("p95_ms", 0.0))
            mx = float(bl.get("max_ms", 0.0))
            ok = p95 <= P95_MAX_MS and mx <= MAX_BLOCK_MS
            rec.record(
                f"perf:latency:{scheme_key.split(':')[1]}",
                f"{label}: p95<={P95_MAX_MS}ms and max<={MAX_BLOCK_MS}ms",
                ok,
                f"p95={p95:.6f}ms max={mx:.6f}ms samples={bl.get('latency_samples')} chunks={bl.get('chunks')}",
                p95_ms=p95,
                max_ms=mx,
            )
    burst = metrics_summary.get("standard:burst")
    if burst:
        bl = burst.get("block_latency", {})
        mx = float(bl.get("max_ms", 0.0))
        rec.record(
            "perf:latency:burst-large-standard",
            f"burst-large max block <= {MAX_BLOCK_MS}ms (safety)",
            mx <= MAX_BLOCK_MS,
            f"p95={bl.get('p95_ms')}ms max={mx:.6f}ms",
            max_ms=mx,
        )

    # ---- Memory gates (requirement 4) ----
    mem_values = {}
    for name in ("memory-base", "memory-scaled"):
        m = metrics_summary.get(f"{name}:byte")
        corp = next(c for c in corpora if c["name"] == name)
        if m:
            rss_kb = int(m.get("peak_rss_kb", 0))
            cap_kb = corp["bytes"] * RSS_FACTOR_MAX / 1024.0
            mem_values[name] = {"rss_kb": rss_kb, "input_bytes": corp["bytes"], "cap_kb": cap_kb}
            rec.record(
                f"mem:cap:{name}",
                f"peak RSS <= {RSS_FACTOR_MAX}x input bytes",
                rss_kb <= cap_kb,
                f"rss={rss_kb} KiB cap={cap_kb:.1f} KiB ratio={rss_kb * 1024 / corp['bytes']:.3f}x",
                rss_kb=rss_kb,
                cap_kb=cap_kb,
            )
        # Independent streaming block-path measurement (1 MiB blocks, no plan
        # materialisation) to cross-check the byte-path RSS.
        try:
            fixed_run = run_kernel(
                binary, root / corp["input"], root / corp["policy"], "fixed", work / name / "mem-fixed"
            )
            frss = int(fixed_run["metrics"].get("peak_rss_kb", 0))
            fcap = corp["bytes"] * RSS_FACTOR_MAX / 1024.0
            mem_values[name]["fixed_rss_kb"] = frss
            rec.record(
                f"mem:cap-fixed:{name}",
                f"fixed-block streaming peak RSS <= {RSS_FACTOR_MAX}x input bytes",
                frss <= fcap,
                f"rss={frss} KiB cap={fcap:.1f} KiB ratio={frss * 1024 / corp['bytes']:.3f}x",
                rss_kb=frss,
                cap_kb=fcap,
            )
        except Exception as exc:  # noqa: BLE001
            rec.record(f"mem:cap-fixed:{name}", "fixed-block memory run", False, str(exc)[:300])
    if "memory-base" in mem_values and "memory-scaled" in mem_values:
        base = mem_values["memory-base"]["rss_kb"]
        scaled = mem_values["memory-scaled"]["rss_kb"]
        scaled_over_base = scaled / base if base else 0.0
        growth = (scaled - base) / base if base else 0.0
        rec.record(
            "mem:scale-ratio",
            f"3x layers/sample scale peak-RSS growth increment <= {RSS_GROWTH_MAX} x baseline",
            growth <= RSS_GROWTH_MAX,
            f"base={base} KiB scaled={scaled} KiB scaled/base={scaled_over_base:.3f} "
            f"growth/base={growth:.3f} (limit {RSS_GROWTH_MAX})",
            base_rss_kb=base,
            scaled_rss_kb=scaled,
            scaled_over_base=scaled_over_base,
            growth_ratio=growth,
        )

    # ---- Diff machinery self-test (requirement 7) ----
    diff_self_test(rec, work)

    # ---- Category hygiene: no rejected category appears in accepted set ----
    hygiene_bad = 0
    for key, account in run_accounts.items():
        if account.get("accepted", 0) != account.get("accepted_sample_count", 0):
            hygiene_bad += 1
    rec.record(
        "hygiene:accepted-set-size",
        "accepted count equals booked sample set size in every run",
        hygiene_bad == 0,
        f"violations={hygiene_bad} runs={len(run_accounts)}",
    )

    report = {
        "generated_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "tool": "tools/verify_matrix.py",
        "quick": bool(args.quick),
        "schemes": schemes,
        "thresholds": {
            "throughput_min_mib_s": THROUGHPUT_MIN_MIB_S,
            "p95_max_ms": P95_MAX_MS,
            "max_block_ms": MAX_BLOCK_MS,
            "rss_factor_max": RSS_FACTOR_MAX,
            "rss_growth_max": RSS_GROWTH_MAX,
        },
        "all_passed": rec.all_passed and not all_diffs,
        "checks": rec.checks,
        "totals": {
            "corpora": len(corpora),
            "scheme_runs": len(run_accounts),
            "diff_count": len(all_diffs),
        },
        "memory": mem_values,
        "metrics_summary": metrics_summary,
    }
    (report_dir / "acceptance-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (report_dir / "diff-list.json").write_text(
        json.dumps({"diff_count": len(all_diffs), "diffs": all_diffs}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (report_dir / "metrics-summary.json").write_text(
        json.dumps(metrics_summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    _write_markdown(report, report_dir / "acceptance.md")

    print("\n==== ACCEPTANCE SUMMARY ====")
    print(f"checks={len(rec.checks)} passed={sum(c['passed'] for c in rec.checks)} "
          f"failed={sum(not c['passed'] for c in rec.checks)} diffs={len(all_diffs)}")
    print(f"report: {report_dir / 'acceptance-report.json'}")
    return 0 if report["all_passed"] else 1


def _sha256(path: Path) -> str | None:
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _write_markdown(report: dict, path: Path) -> None:
    lines = [
        "# GSB Ledger Acceptance Report",
        "",
        f"Generated (UTC): {report['generated_at_utc']}",
        f"Overall: **{'PASS' if report['all_passed'] else 'FAIL'}** "
        f"(checks {sum(c['passed'] for c in report['checks'])}/{len(report['checks'])} passed, "
        f"diff items {report['totals']['diff_count']})",
        "",
        "## Thresholds",
        "",
        f"- byte throughput >= {report['thresholds']['throughput_min_mib_s']} MiB/s",
        f"- adverse cut p95 <= {report['thresholds']['p95_max_ms']} ms, max <= {report['thresholds']['max_block_ms']} ms",
        f"- peak RSS <= {report['thresholds']['rss_factor_max']}x input bytes; scaled growth/base <= {report['thresholds']['rss_growth_max']}",
        "",
        "## Checks",
        "",
        "| Check | Result | Detail |",
        "| --- | --- | --- |",
    ]
    for c in report["checks"]:
        detail = str(c.get("detail", "")).replace("|", "\\|")[:240]
        lines.append(f"| `{c['id']}` | {'PASS' if c['passed'] else 'FAIL'} | {detail} |")
    lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
