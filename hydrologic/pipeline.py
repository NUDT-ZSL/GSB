"""端到端核验管线：生成数据 -> 整块参考 -> 五方案切分内核 -> 账目/报告。"""

from __future__ import annotations

import json
import signal
import time
from typing import Any, Callable

from . import config
from .boundary_inputs import write_boundary_files
from .chunking import (
    PLAN_SEEDS,
    chunk_ranges,
    lexical_boundary_stats,
)
from .depth_sample import INJECTION_PLAN, write_depth_sample
from .kernel import CollectSink, StreamKernel
from .ledger import (
    account_counts,
    compare_results,
    diff_canonical,
    drop_record_rows,
    key_ledger_rows,
    object_ledger_rows,
    write_jsonl,
)
from .reference import parse_whole
from .stream_gen import Emitter, K, Num, RawTokenKey, Str, write_master


# ---------------------------------------------------------------------------
# 通用：带超时的内核运行（边界输入防挂起证据）
# ---------------------------------------------------------------------------

class _Timeout(Exception):
    pass


def _alarm_handler(signum: int, frame: Any) -> None:  # pragma: no cover - 信号路径
    raise _Timeout("kernel parse exceeded time limit")


def run_kernel_on_data(
    data: bytes,
    scheme: str,
    *,
    timeout_seconds: float | None = None,
) -> dict[str, Any]:
    ranges = chunk_ranges(data, scheme)
    sink = CollectSink()
    kernel = StreamKernel(sink=sink)
    old_handler = None
    if timeout_seconds is not None:
        old_handler = signal.signal(signal.SIGALRM, _alarm_handler)
        signal.setitimer(signal.ITIMER_REAL, timeout_seconds)
    try:
        for start, end in ranges:
            kernel.feed(data[start:end])
        kernel.finish()
    except _Timeout as exc:
        return {"result": None, "hung": True, "error": str(exc)}
    finally:
        if timeout_seconds is not None:
            signal.setitimer(signal.ITIMER_REAL, 0.0)
            if old_handler is not None:
                signal.signal(signal.SIGALRM, old_handler)
    return {"result": sink.result, "hung": False, "error": None}


def run_reference(data: bytes) -> dict[str, Any]:
    return parse_whole(data)


# ---------------------------------------------------------------------------
# 独立策略语义校验（不依赖裁决函数自身）
# ---------------------------------------------------------------------------

def independent_policy_check(result: dict[str, Any], strategy: str = config.DUPLICATE_KEY_STRATEGY) -> dict[str, int]:
    """按声明策略从原始出现次序独立核对每个键的裁决，统计误保留/错丢弃。"""
    false_retained = 0
    wrong_dropped = 0
    duplicate_groups = 0
    for obj in result["objects"]:
        groups: dict[str, list[dict[str, Any]]] = {}
        for key in obj["keys"]:
            if key["complete"]:
                groups.setdefault(key["name"], []).append(key)
        for name, occurrences in groups.items():
            if len(occurrences) < 2:
                if occurrences[0]["decision"] != "retained":
                    wrong_dropped += 1
                continue
            duplicate_groups += 1
            if strategy == "last_wins":
                winner = occurrences[-1]
                losers = occurrences[:-1]
            else:
                winner = occurrences[0]
                losers = occurrences[1:]
            if winner["decision"] != "retained" or winner["retained_occ"] != winner["occ"]:
                wrong_dropped += 1
            for loser in losers:
                if loser["decision"] != "dropped":
                    false_retained += 1
                if loser["retained_occ"] != winner["occ"]:
                    wrong_dropped += 1
    return {
        "duplicate_groups": duplicate_groups,
        "false_retained_keys": false_retained,
        "wrongly_dropped_keys": wrong_dropped,
    }


# ---------------------------------------------------------------------------
# 生成端清单 vs 解析结果 第三重核对
# ---------------------------------------------------------------------------

def check_manifest_truth(manifest: dict[str, Any], reference: dict[str, Any]) -> dict[str, Any]:
    top_by_seq = {top["seq"]: top for top in reference["top"]}
    object_by_id = {obj["object_id"]: obj for obj in reference["objects"]}
    mismatches: list[dict[str, Any]] = []
    checked_tops = 0
    checked_keys = 0

    for truth_top in manifest["tops"]:
        seq = truth_top["seq"]
        outcome = top_by_seq.get(seq)
        checked_tops += 1
        if outcome is None:
            mismatches.append({"seq": seq, "problem": "missing top outcome"})
            continue
        if outcome["start"] != truth_top["start"] or outcome["end"] != truth_top["end"]:
            mismatches.append(
                {"seq": seq, "problem": "span mismatch",
                 "manifest": [truth_top["start"], truth_top["end"]],
                 "reference": [outcome["start"], outcome["end"]]}
            )
        expected_status = "rejected" if truth_top["status"] == "depth_rejected" else "accepted"
        if outcome["status"] != expected_status:
            mismatches.append({"seq": seq, "problem": f"status {outcome['status']} != {expected_status}"})

        if truth_top["status"] == "depth_rejected":
            violation = truth_top.get("depth_violation") or {}
            errors = [e for e in reference["errors"] if e["seq"] == seq]
            if not errors:
                mismatches.append({"seq": seq, "problem": "missing depth error"})
            else:
                error = errors[0]
                if error["category"] != config.DEPTH_ERROR_CATEGORY:
                    mismatches.append({"seq": seq, "problem": f"category {error['category']}"})
                if error["top_start"] != truth_top["start"]:
                    mismatches.append({"seq": seq, "problem": "depth top_start mismatch"})
                if violation and error.get("violation_at") != violation.get("violation_at"):
                    mismatches.append({"seq": seq, "problem": "violation_at mismatch"})
        elif outcome["object_id"] is not None:
            obj = object_by_id.get(outcome["object_id"])
            if obj is None:
                mismatches.append({"seq": seq, "problem": "missing top object record"})
                continue
            truth_keys = truth_top.get("top_keys", [])
            ref_keys = obj["keys"]
            if len(ref_keys) != len(truth_keys):
                mismatches.append(
                    {"seq": seq, "problem": f"top key count {len(ref_keys)} != manifest {len(truth_keys)}"}
                )
                continue
            for truth_key, ref_key in zip(truth_keys, ref_keys):
                checked_keys += 1
                for field in ("name", "token_start", "token_end", "content_start", "content_end"):
                    if ref_key.get(field) != truth_key.get(field):
                        mismatches.append(
                            {"seq": seq, "key": truth_key["name"], "problem": f"key field {field}",
                             "manifest": truth_key.get(field), "reference": ref_key.get(field)}
                        )
    return {"checked_tops": checked_tops, "checked_top_keys": checked_keys, "mismatches": mismatches}


# ---------------------------------------------------------------------------
# 脆弱键全切分位置扫描（任务第 3 条的加强证据）
# ---------------------------------------------------------------------------

def build_vulnerable_stream() -> bytes:
    emitter = Emitter(99001)
    emitter.add_top(
        "vulnerable_keys",
        [
            (K("化学需氧量", "utf8"), Num("18.20")),
            (K("化学需氧量", "escape"), Num("19.00")),
            (K("水温", "mix"), Num("21.1")),
            (RawTokenKey(b'"\xe6\xb0\xb4\\u6e29"', "水温"), Num("22.0")),
            (K("总磷", "escape"), Num("0.09")),
            (K("总磷", "utf8"), Num("0.11")),
            (K("water_level"), Num("1.0")),
            (K("water_level"), Num("2.0")),
            (K("remark"), Str('切分测试："引号"\\反斜杠\n\t与\\u4e95\\u4f4d')),
        ],
        prefix=b"",
    )
    return bytes(emitter.buf)


def vulnerable_split_sweep() -> dict[str, Any]:
    data = build_vulnerable_stream()
    reference = parse_whole(data)
    total_diffs = 0
    failing: list[dict[str, Any]] = []
    for split in range(1, len(data)):
        sink = CollectSink()
        kernel = StreamKernel(sink=sink)
        kernel.feed(data[:split])
        kernel.feed(data[split:])
        kernel.finish()
        diffs = compare_results(reference, sink.result)
        if diffs:
            total_diffs += len(diffs)
            if len(failing) < 10:
                failing.append({"split_byte": split, "diffs": diffs[:3]})
    policy = independent_policy_check(reference)
    return {
        "stream_bytes": len(data),
        "split_positions_tested": len(data) - 1,
        "feed_shape": "two chunks [0:i) and [i:n) for every i",
        "diff_count": total_diffs,
        "failing_positions": failing,
        "policy_check": policy,
        "pass": total_diffs == 0 and policy["false_retained_keys"] == 0 and policy["wrongly_dropped_keys"] == 0,
    }


# ---------------------------------------------------------------------------
# 主正确性矩阵
# ---------------------------------------------------------------------------

def run_correctness(write_files: bool = True) -> dict[str, Any]:
    config.ensure_dirs()
    started = time.perf_counter()
    stream_path, manifest_path = write_master()
    data = stream_path.read_bytes()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    reference = parse_whole(data)
    reference_counts = account_counts(reference)
    reference_policy = independent_policy_check(reference)

    if write_files:
        write_jsonl(
            config.REFERENCE_KEY_LEDGER_PATH,
            key_ledger_rows(reference, batch="master", scheme=config.WHOLE_REFERENCE),
        )
        write_jsonl(
            config.REFERENCE_OBJECT_LEDGER_PATH,
            object_ledger_rows(reference, batch="master", scheme=config.WHOLE_REFERENCE),
        )
        write_jsonl(
            config.DROP_RECORDS_PATH,
            drop_record_rows(reference, batch="master", scheme=config.WHOLE_REFERENCE),
        )

    scheme_reports: list[dict[str, Any]] = []
    plan_doc: dict[str, Any] = {"generator_seed": config.GENERATOR_SEED, "schemes": {}}
    ref_drop_rows = drop_record_rows(reference, batch="master", scheme=config.WHOLE_REFERENCE)

    for scheme in config.CHUNK_SCHEMES:
        ranges = chunk_ranges(data, scheme)
        stats = lexical_boundary_stats(data, ranges)
        plan_doc["schemes"][scheme] = {
            "seed": PLAN_SEEDS[scheme],
            "stats": stats,
            "ranges": None if scheme == config.SCHEME_BYTEWISE else [[start, end] for start, end in ranges],
        }

        sink = CollectSink()
        kernel = StreamKernel(sink=sink)
        for start, end in ranges:
            kernel.feed(data[start:end])
        kernel.finish()
        candidate = sink.result

        diffs = compare_results(reference, candidate)
        counts = account_counts(candidate)
        policy = independent_policy_check(candidate)
        cand_drop_rows = drop_record_rows(candidate, batch="master", scheme=scheme)
        drop_core_fields = (
            "strategy", "policy_basis", "top_seq", "top_start", "top_end",
            "object_id", "object_path", "object_start", "object_end",
            "key_name", "dropped_occurrence", "retained_occurrence",
            "dropped_key_token_start", "dropped_key_token_end",
            "dropped_key_content_start", "dropped_key_content_end", "decision_reason",
        )
        ref_drop_core = [{field: row[field] for field in drop_core_fields} for row in ref_drop_rows]
        cand_drop_core = [{field: row[field] for field in drop_core_fields} for row in cand_drop_rows]
        drop_diffs = diff_canonical(ref_drop_core, cand_drop_core)

        if write_files:
            write_jsonl(
                config.DATA_DIR / f"ledger_{scheme}.jsonl",
                key_ledger_rows(candidate, batch="master", scheme=scheme),
            )
            write_jsonl(
                config.DATA_DIR / f"object_ledger_{scheme}.jsonl",
                object_ledger_rows(candidate, batch="master", scheme=scheme),
            )

        counts_match = counts == reference_counts
        scheme_reports.append(
            {
                "scheme": scheme,
                "seed": PLAN_SEEDS[scheme],
                "chunk_stats": stats,
                "reference_counts": reference_counts,
                "kernel_counts": counts,
                "counts_match": counts_match,
                "diff_count": len(diffs),
                "diffs_sample": diffs[:20],
                "drop_record_diff_count": len(drop_diffs),
                "drop_diffs_sample": drop_diffs[:10],
                "policy_check": policy,
                "pass": len(diffs) == 0
                and counts_match
                and len(drop_diffs) == 0
                and policy["false_retained_keys"] == 0
                and policy["wrongly_dropped_keys"] == 0,
            }
        )

    if write_files:
        with open(config.CHUNK_PLAN_PATH, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(plan_doc, handle, ensure_ascii=False, separators=(",", ":"))
            handle.write("\n")

    manifest_check = check_manifest_truth(manifest, reference)
    sweep = vulnerable_split_sweep()
    elapsed = time.perf_counter() - started

    report = {
        "batch": "master",
        "seed": config.GENERATOR_SEED,
        "stream_file": config.MASTER_STREAM_PATH.name,
        "stream_bytes": len(data),
        "stream_sha256": manifest["stream_sha256"],
        "top_object_count": manifest["top_object_count"],
        "depth_rejected_in_generator": manifest["depth_rejected_count"],
        "strategy": config.DUPLICATE_KEY_STRATEGY,
        "max_nesting_depth": config.MAX_NESTING_DEPTH,
        "reference_counts": reference_counts,
        "reference_policy_check": reference_policy,
        "schemes": scheme_reports,
        "manifest_truth_check": manifest_check,
        "vulnerable_split_sweep": sweep,
        "elapsed_seconds": round(elapsed, 3),
        "all_schemes_zero_diff": all(item["diff_count"] == 0 for item in scheme_reports),
        "all_schemes_pass": all(item["pass"] for item in scheme_reports),
        "manifest_check_pass": not manifest_check["mismatches"],
        "sweep_pass": sweep["pass"],
    }
    if write_files:
        config.REPORT_DIR.mkdir(parents=True, exist_ok=True)
        config.CORRECTNESS_REPORT_PATH.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
    return {"report": report, "reference": reference, "manifest": manifest}


# ---------------------------------------------------------------------------
# 深度注入套件
# ---------------------------------------------------------------------------

def _accepted_markers(result: dict[str, Any]) -> list[int]:
    objects = {obj["object_id"]: obj for obj in result["objects"]}
    markers: list[int] = []
    for top in result["top"]:
        if top["status"] != "accepted" or top["object_id"] is None:
            continue
        obj = objects.get(top["object_id"])
        if obj is None:
            continue
        for key in obj["keys"]:
            if key["name"] == "marker" and key["decision"] == "retained":
                markers.append(int(key["value"]))
    return markers


def run_depth_suite(write_files: bool = True) -> dict[str, Any]:
    config.ensure_dirs()
    stream_path, manifest_path = write_depth_sample()
    data = stream_path.read_bytes()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    reference = parse_whole(data)

    scheme_metrics: list[dict[str, Any]] = []
    results_by_scheme: dict[str, dict[str, Any]] = {config.WHOLE_REFERENCE: reference}

    for scheme in (config.WHOLE_REFERENCE,) + config.CHUNK_SCHEMES:
        if scheme == config.WHOLE_REFERENCE:
            result = reference
            hung = False
        else:
            outcome = run_kernel_on_data(data, scheme, timeout_seconds=20)
            hung = outcome["hung"]
            result = outcome["result"]
            results_by_scheme[scheme] = result
        errors = [e for e in result["errors"] if e["category"] == config.DEPTH_ERROR_CATEGORY]
        located = 0
        location_mismatches: list[dict[str, Any]] = []
        for injected in manifest["injected"]:
            match = next(
                (
                    e
                    for e in errors
                    if e["category"] == config.DEPTH_ERROR_CATEGORY
                    and e["top_start"] == injected["start"]
                ),
                None,
            )
            if (
                match is not None
                and match["start"] == injected["start"]
                and match["end"] == injected["end"]
                and match.get("violation_at") == injected["violation_at"]
            ):
                located += 1
            else:
                location_mismatches.append(
                    {
                        "injected_start": injected["start"],
                        "expected_violation_at": injected["violation_at"],
                        "matched_error": match,
                    }
                )
        markers = _accepted_markers(result)
        expected_markers = manifest["expected_normal_markers"]
        correct_markers = sum(1 for actual, expected in zip(markers, expected_markers) if actual == expected)
        continuation_rate = correct_markers / max(1, len(expected_markers))
        scheme_metrics.append(
            {
                "scheme": scheme,
                "hung": hung,
                "depth_error_count": len(errors),
                "injected_count": len(manifest["injected"]),
                "located_count": located,
                "location_rate": round(located / max(1, len(manifest["injected"])), 6),
                "location_mismatches": location_mismatches,
                "produced_markers": markers,
                "expected_markers": expected_markers,
                "correct_marker_count": correct_markers,
                "continuation_rate": round(continuation_rate, 6),
                "pass": not hung
                and located == len(manifest["injected"])
                and continuation_rate >= 0.95,
            }
        )

    report = {
        "sample_file": config.DEPTH_STREAM_PATH.name,
        "seed": config.DEPTH_SAMPLE_SEED,
        "max_nesting_depth": config.MAX_NESTING_DEPTH,
        "injection_plan": [
            {"position": pos, "declared_depth": depth, "via_array": via}
            for pos, depth, via in INJECTION_PLAN
        ],
        "schemes": scheme_metrics,
        "all_pass": all(item["pass"] for item in scheme_metrics),
    }
    if write_files:
        config.DEPTH_REPORT_PATH.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        from .ledger import error_record_rows

        write_jsonl(
            config.DATA_DIR / "depth_error_records.jsonl",
            error_record_rows(reference, batch="depth_injection", scheme=config.WHOLE_REFERENCE),
        )
    return {"report": report, "reference": reference, "manifest": manifest}


# ---------------------------------------------------------------------------
# 边界输入套件
# ---------------------------------------------------------------------------

def run_boundary_suite(write_files: bool = True) -> dict[str, Any]:
    config.ensure_dirs()
    cases = write_boundary_files()
    account_rows: list[dict[str, Any]] = []
    case_reports: list[dict[str, Any]] = []
    references: dict[str, dict[str, Any]] = {}

    for case in cases:
        data = case["data"]
        case_id = case["case_id"]
        reference = parse_whole(data)
        references[case_id] = reference
        ref_counts = account_counts(reference)
        ref_policy = independent_policy_check(reference)
        scheme_items: list[dict[str, Any]] = []

        for scheme in (config.WHOLE_REFERENCE,) + config.CHUNK_SCHEMES:
            if scheme == config.WHOLE_REFERENCE:
                candidate = reference
                hung = False
            else:
                outcome = run_kernel_on_data(data, scheme, timeout_seconds=15)
                hung = outcome["hung"]
                candidate = outcome["result"]
            counts = account_counts(candidate)
            diffs = [] if scheme == config.WHOLE_REFERENCE else compare_results(reference, candidate)
            account_rows.append(
                {
                    "case_id": case_id,
                    "scheme": scheme,
                    "hung": hung,
                    **counts,
                    "diff_count": len(diffs),
                }
            )
            scheme_items.append(
                {
                    "scheme": scheme,
                    "hung": hung,
                    "counts": counts,
                    "diff_count": len(diffs),
                    "diffs_sample": diffs[:10],
                    "pass": not hung and len(diffs) == 0 and counts == ref_counts,
                }
            )

        expect = case["expect"]
        expectation_checks: dict[str, bool] = {}
        for key, expected_value in expect.items():
            if key in ref_counts:
                expectation_checks[key] = ref_counts[key] == expected_value
        if "error_category" in expect:
            cats = [e["category"] for e in reference["errors"]]
            expectation_checks["error_category"] = expect["error_category"] in cats
        if "partial_key_name" in expect:
            partial_names = [
                key["name"]
                for obj in reference["objects"]
                for key in obj["keys"]
                if not key["complete"]
            ]
            expectation_checks["partial_key_name"] = expect["partial_key_name"] in partial_names

        case_reports.append(
            {
                "case_id": case_id,
                "description": case["description"],
                "bytes": len(data),
                "reference_counts": ref_counts,
                "reference_policy_check": ref_policy,
                "expect": expect,
                "expectation_checks": expectation_checks,
                "expectations_pass": all(expectation_checks.values()),
                "schemes": scheme_items,
                "all_schemes_pass": all(item["pass"] for item in scheme_items),
            }
        )

    report = {
        "cases": case_reports,
        "all_pass": all(case["expectations_pass"] and case["all_schemes_pass"] for case in case_reports),
    }
    if write_files:
        write_jsonl(config.DATA_DIR / "boundary_accounts.jsonl", account_rows)
        config.BOUNDARY_REPORT_PATH.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
    return {"report": report, "references": references}
