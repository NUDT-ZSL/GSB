"""验收器：以内嵌原始波形为真值、全量顺序解码为独立基准做逐项核对。

核对范围：
- 装载错误清单的字段路径与记录标识；
- 归档索引/编码无损（每块解码 == 真值切片，故障块除外）；
- 每个查询的时刻->序号换算、二分命中集合、块内偏移表；
- 片段逐采样比对（有效值必须与真值完全相等；缺口必须为空标记）；
- 重叠裁决、损坏标记、缺口与修复来源的分支正确性；
- 解码字节账目恒等式、与全量基准的节省对照；
- SQLite 账目内容与重复执行一致性。
"""
from __future__ import annotations
import shutil
import tempfile
import traceback
from pathlib import Path
from typing import Any

import numpy as np

from . import paths
from .archive import load_archive_manifest
from .index import build_offset_plan
from .ledger import Ledger
from .loader import load_sample
from .model import canonical_json, dump_json, load_json
from .retrieve import load_record_meta, retrieve_query


REQUIRED_LOAD_ERRORS: dict[str, str] = {
    "REC-ERR-001": "missing_field",
    "REC-ERR-002": "channel_not_declared",
    "REC-ERR-003": "sample_rate_conflict",
    "REC-ERR-004": "missing_field",
    "REC-ERR-005": "invalid_start_time",
    "REC-ERR-006": "missing_field",
}


def _check(checks: list[dict[str, Any]], cid: str, title: str, condition: bool, detail: str = "") -> bool:
    checks.append(
        {"id": cid, "title": title, "passed": bool(condition), "detail": detail}
    )
    return bool(condition)


def run_verification(
    sample_dir: Path | str = paths.DEFAULT_SAMPLE_DIR,
    run_dir: Path | str = paths.DEFAULT_RUN_DIR,
) -> dict[str, Any]:
    sample_dir = Path(sample_dir)
    run_dir = Path(run_dir)
    checks: list[dict[str, Any]] = []
    query_reports: list[dict[str, Any]] = []

    bundle = load_sample(sample_dir)
    manifest = load_archive_manifest(run_dir)
    load_report = load_json(paths.reports_dir(run_dir) / paths.LOAD_REPORT_NAME)
    baseline = load_json(paths.baseline_dir(run_dir) / paths.BASELINE_ACCOUNT_NAME)
    baseline_npz = np.load(paths.baseline_dir(run_dir) / paths.BASELINE_DECODED_NPZ_NAME)
    injection_log = load_json(run_dir / paths.INJECTION_LOG_NAME)
    queries_payload = load_json(paths.input_dir(sample_dir) / paths.QUERIES_NAME)
    record_meta = load_record_meta(sample_dir)

    array_key_by_channel = {
        (rec.station, rec.channel): rec.array_key for rec in bundle.records
    }
    corrupt_block_ids = {
        action["block_id"]
        for action in injection_log.get("actions", [])
        if action["action"] == "corrupt_payload"
    }
    removed_block_ids = {
        action["block_id"]
        for action in injection_log.get("actions", [])
        if action["action"] == "remove_block_file"
    }
    fault_block_ids = corrupt_block_ids | removed_block_ids

    # ---------- 1. 样本真值与装载错误 ----------
    truth_ok = all(
        key in bundle.arrays and bundle.arrays[key].dtype == np.int32
        for key in array_key_by_channel.values()
    )
    _check(
        checks, "sample.truth_embedded", "样本内嵌 int32 原始波形真值齐全",
        truth_ok and len(bundle.arrays) >= 5,
        f"NPZ 数组 {sorted(bundle.arrays.keys())}",
    )

    errors_by_record: dict[str, list[dict[str, Any]]] = {}
    for err in load_report["errors"]:
        errors_by_record.setdefault(err["record_id"], []).append(err)
    load_detail = []
    load_pass = True
    for record_id, expected_code in REQUIRED_LOAD_ERRORS.items():
        errs = errors_by_record.get(record_id, [])
        matched = [e for e in errs if e["code"] == expected_code]
        paths_ok = all(e["field_path"].startswith("waveform_records.json:records[") for e in matched)
        ok = bool(matched) and paths_ok
        load_pass = load_pass and ok
        load_detail.append(
            f"{record_id} 期望 {expected_code} -> "
            f"{[(e['code'], e['field_path']) for e in errs]}"
        )
    _check(
        checks, "load.errors", "装载错误清单覆盖缺字段/未声明通道/采样率冲突/坏时刻",
        load_pass
        and load_report["valid_records"] == 5
        and load_report["load_error_count"] >= len(REQUIRED_LOAD_ERRORS),
        "；".join(load_detail)
        + f"；有效记录 {load_report['valid_records']} 条，错误条目 {load_report['load_error_count']} 条",
    )
    _check(
        checks, "load.index_preview", "逐台站逐通道块起止序号索引已生成",
        load_report["block_index_preview"]["channel_count"] == 5
        and all(ch["blocks"] for ch in load_report["block_index_preview"]["channels"]),
        f"channels={load_report['block_index_preview']['channel_count']}",
    )

    # ---------- 2. 归档索引与无损编码核对 ----------
    archive_detail = []
    archive_pass = True
    for block in manifest.blocks:
        key = (block.station, block.channel)
        array_key = array_key_by_channel.get(key)
        truth = bundle.arrays[array_key]
        baseline_key = f"{block.station}__{block.channel}__b{block.block_index:04d}"
        if block.block_id in removed_block_ids:
            exists = (run_dir / block.block_file).exists()
            if exists:
                archive_pass = False
                archive_detail.append(f"{block.block_id} 应已删除但文件仍存在")
            continue
        base_arr = baseline_npz[baseline_key] if baseline_key in baseline_npz.files else None
        expected_slice = truth[block.seq_start : block.seq_end]
        if block.block_id in corrupt_block_ids:
            row = next(r for r in baseline["blocks"] if r["block_id"] == block.block_id)
            if row["decode_status"] == "ok":
                archive_pass = False
                archive_detail.append(f"损坏块 {block.block_id} 基准核验竟为 ok")
            continue
        if base_arr is None or base_arr.shape != expected_slice.shape or not np.array_equal(
            base_arr, expected_slice
        ):
            archive_pass = False
            archive_detail.append(f"{block.block_id} 基准解码与真值切片不一致")
    _check(
        checks, "archive.lossless_vs_truth",
        "全部正常块编码无损且块序号切片与内嵌真值一致（故障块除外）",
        archive_pass,
        "；".join(archive_detail)
        or f"核对 {len(manifest.blocks)} 个块，故障块 {sorted(fault_block_ids)}",
    )
    total_manifest_bytes = sum(b.encoded_bytes for b in manifest.blocks)
    _check(
        checks, "baseline.account_totals", "全量基准字节账目与清单载荷合计一致",
        baseline["overall"]["total_blocks"] == len(manifest.blocks)
        and baseline["overall"]["total_compressed_bytes"] == total_manifest_bytes
        and baseline["overall"]["total_raw_bytes"] == sum(b.raw_bytes for b in manifest.blocks),
        f"baseline blocks={baseline['overall']['total_blocks']} "
        f"compressed={baseline['overall']['total_compressed_bytes']} "
        f"vs manifest {total_manifest_bytes}",
    )

    # ---------- 3. 逐查询核对 ----------
    ledger = Ledger(paths.ledger_path(run_dir))
    try:
        for qraw in queries_payload["queries"]:
            qid = qraw["query_id"]
            qchecks: list[dict[str, Any]] = []
            qreport: dict[str, Any] = {"query_id": qid, "scenario": qraw.get("scenario")}
            try:
                stored_path = paths.outputs_dir(run_dir) / f"retrieval_{qid}.json"
                stored = load_json(stored_path)
                outcome = retrieve_query(
                    qraw, manifest, run_dir,
                    record_meta=record_meta, baseline_account=baseline,
                )
                res = outcome.result

                det_ok = canonical_json(res) == canonical_json(stored)
                _check(qchecks, f"{qid}.deterministic", "重复回取结果 JSON 与首次一致", det_ok)

                npz_path = paths.fragments_dir(run_dir) / f"{qid}.npz"
                frag_npz = np.load(npz_path)
                npz_ok = (
                    np.array_equal(frag_npz["values"], outcome.values)
                    and np.array_equal(frag_npz["valid"], outcome.valid)
                    and np.array_equal(frag_npz["repaired"], outcome.repaired)
                    and np.array_equal(frag_npz["indices"], outcome.indices)
                )
                _check(qchecks, f"{qid}.npz", "片段 NPZ 与内存结果一致", npz_ok)

                conv = res["index_conversion"]
                conv_ok = (
                    conv["idx_start"] == int(qraw["idx_start_ground_truth"])
                    and conv["idx_end"] == int(qraw["idx_end_ground_truth"])
                )
                _check(qchecks, f"{qid}.conversion", "起止时刻精确换算到采样序号", conv_ok,
                       f"[{conv['idx_start']},{conv['idx_end']}) vs "
                       f"grid [{qraw['idx_start_ground_truth']},"
                       f"{qraw['idx_end_ground_truth']})")

                index = manifest.index_for(qraw["station"], qraw["channel"])
                expected_hits = index.hit_blocks(conv["idx_start"], conv["idx_end"])
                got_ids = [row["block_id"] for row in res["hit_blocks"]]
                expected_ids = [b.block_id for b in expected_hits]
                hits_ok = got_ids == expected_ids
                _check(qchecks, f"{qid}.hit_set", "二分定位命中块集合正确且窗口外块未解码",
                       hits_ok, f"got={got_ids} expected={expected_ids}")

                offset_ok = True
                offset_details = []
                for row in res["offset_table"]:
                    block = manifest.get_block(row["block_id"])
                    plan = build_offset_plan(block, conv["idx_start"], conv["idx_end"])
                    ok = (
                        plan is not None
                        and row["offset_start"] == plan.offset_start
                        and row["decode_count"] == plan.decode_count
                        and row["seq_start"] == plan.seq_start
                        and row["seq_end"] == plan.seq_end
                    )
                    offset_ok = offset_ok and ok
                    offset_details.append(
                        f"{row['block_id']}:off={row['offset_start']},"
                        f"n={row['decode_count']}"
                    )
                _check(qchecks, f"{qid}.offsets", "块内起始偏移与采样条数正确", offset_ok,
                       "；".join(offset_details))

                array_key = array_key_by_channel[(qraw["station"], qraw["channel"])]
                truth = bundle.arrays[array_key]
                values = outcome.values
                valid = outcome.valid.astype(bool)
                repaired = outcome.repaired.astype(bool)
                mismatch: list[tuple[Any, ...]] = []
                exact_count = 0
                for pos in range(values.size):
                    gidx = conv["idx_start"] + pos
                    tv = int(truth[gidx])
                    if valid[pos]:
                        if int(values[pos]) != tv:
                            mismatch.append((gidx, int(values[pos]), tv))
                            if len(mismatch) >= 5:
                                break
                        else:
                            exact_count += 1
                    elif int(values[pos]) != 0:
                        mismatch.append((gidx, int(values[pos]), "gap-placeholder-zero"))
                truth_ok_q = not mismatch
                _check(
                    qchecks, f"{qid}.truth_samples",
                    "片段逐采样点与内嵌真值一致（缺口位置为空标记）",
                    truth_ok_q,
                    f"有效精确点={exact_count}，修复点={int(repaired.sum())}，"
                    f"缺口点={int((~valid).sum())}，不一致={mismatch[:3]}",
                )

                intervals = res["provenance_intervals"]
                cover_ok = (
                    intervals
                    and intervals[0]["seq_start"] == conv["idx_start"]
                    and intervals[-1]["seq_end"] == conv["idx_end"]
                    and all(
                        intervals[i]["seq_end"] == intervals[i + 1]["seq_start"]
                        for i in range(len(intervals) - 1)
                    )
                )
                source_ok = True
                for iv in intervals:
                    length = iv["seq_end"] - iv["seq_start"]
                    if iv["source_offset_end"] - iv["source_offset_start"] != length:
                        source_ok = False
                    if iv["kind"] in ("value", "repaired") and iv["source_block_id"]:
                        base_key = iv["source_block_id"].replace(".", "__")
                        base_arr = baseline_npz[base_key]
                        seg = base_arr[iv["source_offset_start"] : iv["source_offset_end"]]
                        local_start = iv["seq_start"] - conv["idx_start"]
                        frag_seg = values[local_start : local_start + length]
                        if not np.array_equal(seg, frag_seg):
                            source_ok = False
                _check(qchecks, f"{qid}.provenance", "来源区间连续覆盖且可回溯到基准块切片",
                       cover_ok and source_ok, f"区间数={len(intervals)}")

                acc = res["account"]
                identity_ok = (
                    acc["total_decoded_compressed_bytes"]
                    == sum(r["payload_bytes"] for r in res["hit_blocks"])
                    + acc["repair_extra_compressed_bytes"]
                    and acc["hit_blocks"] == len(res["hit_blocks"])
                    and acc["blocks_read"] + acc["blocks_missing"] == acc["hit_blocks"]
                )
                _check(qchecks, f"{qid}.account_identity", "解码字节/块数账目恒等式成立",
                       identity_ok)

                snapshot = ledger.get_snapshot(qid)
                sig_prod = ledger.account_signature(qid)
                ledger_ok = (
                    snapshot is not None
                    and len(snapshot["block_hits"]) == len(res["hit_blocks"])
                    and sig_prod != ""
                )
                # 在临时副本上重放两次同一查询，验证重复执行账目一致且不污染生产台账。
                tmp_dir = Path(tempfile.mkdtemp(prefix="gsb-verify-ledger-"))
                sig_replay_1 = sig_replay_2 = ""
                try:
                    tmp_db = tmp_dir / paths.LEDGER_NAME
                    shutil.copy2(paths.ledger_path(run_dir), tmp_db)
                    tmp_ledger = Ledger(tmp_db)
                    try:
                        tmp_ledger.upsert_result(stored, action="verify-replay-1")
                        sig_replay_1 = tmp_ledger.account_signature(qid)
                        tmp_ledger.upsert_result(stored, action="verify-replay-2")
                        sig_replay_2 = tmp_ledger.account_signature(qid)
                    finally:
                        tmp_ledger.close()
                finally:
                    shutil.rmtree(tmp_dir, ignore_errors=True)
                ledger_ok = (
                    ledger_ok
                    and sig_prod == sig_replay_1 == sig_replay_2
                )
                _check(qchecks, f"{qid}.ledger_idempotent",
                       "SQLite 账目持久化且重复执行账目一致", ledger_ok,
                       f"signature={sig_prod[:16]}...")

                bc = res.get("baseline_comparison", {})
                saving_ok = (
                    bc.get("baseline_archive_compressed_bytes")
                    == baseline["overall"]["total_compressed_bytes"]
                    and bc.get("savings_vs_archive_bytes")
                    == bc.get("baseline_archive_compressed_bytes", 0)
                    - acc["total_decoded_compressed_bytes"]
                )
                _check(qchecks, f"{qid}.savings", "回取相对全量基准的解码量节省账目正确",
                       saving_ok,
                       f"query={acc['total_decoded_compressed_bytes']}B, "
                       f"archive_base={bc.get('baseline_archive_compressed_bytes')}B, "
                       f"save={bc.get('savings_vs_archive_bytes')}B "
                       f"({bc.get('savings_vs_archive_pct')}%)")

                qchecks.extend(_scenario_checks(qraw, res))
                qreport["passed"] = all(c["passed"] for c in qchecks)
                qreport["checks"] = qchecks
                qreport["summary"] = {
                    "hit_blocks": acc["hit_blocks"],
                    "valid": res["fragment"]["valid_count"],
                    "repaired": res["fragment"]["repaired_count"],
                    "gap": res["fragment"]["gap_count"],
                    "credibility": res["credibility"]["status"],
                }
            except Exception as exc:  # 单查询失败不中断整体验收
                qreport["passed"] = False
                qreport["error"] = f"{type(exc).__name__}: {exc}"
                qreport["traceback"] = traceback.format_exc(limit=6)
                _check(qchecks, f"{qid}.exception", "查询核对过程无异常", False, qreport["error"])
                qreport["checks"] = qchecks
            query_reports.append(qreport)
    finally:
        ledger.close()

    query_pass = all(qr.get("passed") for qr in query_reports)
    _check(
        checks, "queries.all", "全部 11 个查询的偏移/片段/账目/分支核对通过",
        query_pass and len(query_reports) == len(queries_payload["queries"]),
        f"{sum(1 for q in query_reports if q.get('passed'))}/{len(query_reports)} 查询通过",
    )

    required_scenario_ids = {
        "scenario.cross_boundary",
        "scenario.checksum_failure",
        "scenario.overlap",
        "scenario.corrupt_repair",
        "scenario.missing_gap",
    }
    seen_scenario = {
        c["id"]
        for qr in query_reports
        for c in qr.get("checks", [])
        if c["id"].startswith("scenario.")
    }
    _check(
        checks, "scenarios.required_coverage",
        "跨块边界/块校验失败/相邻块重叠三类必查场景及修复/缺口分支均被核对",
        required_scenario_ids.issubset(seen_scenario),
        f"scenario checks={sorted(seen_scenario)}",
    )

    all_passed = all(c["passed"] for c in checks) and all(
        c["passed"] for qr in query_reports for c in qr.get("checks", [])
    )
    report = {
        "schema": "gsb-verify-report/v1",
        "all_passed": all_passed,
        "sample_dir": str(sample_dir),
        "run_dir": str(run_dir),
        "summary": {
            "top_level_checks": len(checks),
            "top_level_failed": sum(1 for c in checks if not c["passed"]),
            "queries": len(query_reports),
            "queries_passed": sum(1 for q in query_reports if q.get("passed")),
            "query_checks": sum(len(q.get("checks", [])) for q in query_reports),
            "query_checks_failed": sum(
                1 for q in query_reports for c in q.get("checks", []) if not c["passed"]
            ),
            "blocks_archived": len(manifest.blocks),
            "fault_blocks": sorted(fault_block_ids),
        },
        "checks": checks,
        "queries": query_reports,
    }
    dump_json(paths.reports_dir(run_dir) / paths.VERIFY_REPORT_NAME, report)
    return report


def _scenario_checks(qraw: dict[str, Any], res: dict[str, Any]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    scenario = qraw.get("scenario", "")

    def add(cid: str, title: str, ok: bool, detail: str = "") -> None:
        checks.append({"id": cid, "title": title, "passed": bool(ok), "detail": detail})

    hit_ids = [h["block_id"] for h in res["hit_blocks"]]
    offsets = {row["block_id"]: row for row in res["offset_table"]}
    cred = res["credibility"]

    if scenario == "cross_block_boundary":
        b0, b1 = "STA01.BHZ.b0000", "STA01.BHZ.b0001"
        ok = (
            hit_ids == [b0, b1]
            and offsets[b0]["offset_start"] == 3800
            and offsets[b0]["decode_count"] == 296
            and offsets[b1]["offset_start"] == 0
            and offsets[b1]["decode_count"] == 404
            and res["fragment"]["gap_count"] == 0
        )
        add("scenario.cross_boundary", "跨块边界窗口偏移计算正确（4096 边界）", ok,
            f"hits={hit_ids}; b0={offsets.get(b0)}; b1={offsets.get(b1)}")

    if scenario == "adjacent_overlap":
        overlaps = res["overlap_records"]
        target = next(
            (o for o in overlaps if o["seq_start"] == 1900 and o["seq_end"] == 2000),
            None,
        )
        ok = (
            target is not None
            and target["winner_block_id"] == "STA02.BHZ.b0000"
            and target["loser_block_ids"] == ["STA02.BHZ.b0001"]
            and target["discarded"][0]["offset_start"] == 156
            and target["discarded"][0]["decode_count"] == 100
            and res["fragment"]["gap_count"] == 0
        )
        add("scenario.overlap", "相邻块重叠按先写入块取舍并写明丢弃区间", ok,
            canonical_json(target) if target else "未找到 [1900,2000) 重叠裁决")

    if scenario == "checksum_failure":
        corrupt = [c for c in res["corruption_records"] if c["block_id"] == "STA03.BHZ.b0002"]
        gaps = res["gap_records"]
        target_gap = next(
            (g for g in gaps if g["seq_start"] == 3200 and g["seq_end"] == 4200), None
        )
        ok = (
            bool(corrupt)
            and corrupt[0]["digest_status"]
            in ("payload_corrupt", "content_corrupt", "decode_error")
            and target_gap is not None
            and target_gap["block_id"] == "STA03.BHZ.b0002"
            and res["fragment"]["gap_count"] == 1000
            and cred["status"] == "degraded"
            and any(u["block_id"] == "STA03.BHZ.b0002" for u in cred["untrusted_intervals"])
        )
        add("scenario.checksum_failure", "块校验失败输出损坏标记/降级并保留缺口", ok,
            f"corrupt={[c['digest_status'] for c in corrupt]}; "
            f"gap={target_gap}; credibility={cred['status']}")

    if scenario == "corrupt_with_neighbor_repair":
        repairs = res["repair_records"]
        target = next(
            (r for r in repairs if r["seq_start"] == 3300 and r["seq_end"] == 3500), None
        )
        ok = (
            target is not None
            and target["fault_block_id"] == "STA04.BHZ.b0001"
            and target["source_block_id"] == "STA04.BHZ.b0002"
            and target["source_offset_start"] == 100
            and target["source_offset_end"] == 300
            and res["fragment"]["repaired_count"] == 200
            and res["fragment"]["gap_count"] == 0
            and cred["status"] == "repaired"
        )
        add("scenario.corrupt_repair", "损坏块由重叠可信邻块补齐并标注来源", ok,
            canonical_json(target) if target else "未找到修复记录")

    if scenario == "missing_block_gap":
        missing_hit = next(
            (h for h in res["hit_blocks"] if h["block_id"] == "STA05.BHZ.b0002"), None
        )
        gap = next(
            (g for g in res["gap_records"] if g["seq_start"] == 2200 and g["seq_end"] == 2800),
            None,
        )
        ok = (
            missing_hit is not None
            and missing_hit["decode"]["status"] == "missing_file"
            and gap is not None
            and res["fragment"]["gap_count"] == 600
            and cred["status"] == "degraded"
        )
        add("scenario.missing_gap", "块文件缺失保留缺口标记且不以零填补", ok,
            f"hit_status={missing_hit['decode']['status'] if missing_hit else None}; gap={gap}")

    if scenario == "gap_with_valid_edges":
        gap = next(
            (g for g in res["gap_records"] if g["seq_start"] == 2000 and g["seq_end"] == 3000),
            None,
        )
        ok = gap is not None and res["fragment"]["valid_count"] == 400 and res["fragment"]["gap_count"] == 1000
        add("scenario.gap_cross", "缺口两侧正常片段正确拼接", ok, canonical_json(gap))

    if scenario == "corrupt_no_coverage":
        gap = next(
            (g for g in res["gap_records"] if g["seq_start"] == 2400 and g["seq_end"] == 2800),
            None,
        )
        ok = (
            gap is not None
            and gap["block_id"] == "STA04.BHZ.b0001"
            and cred["status"] == "degraded"
        )
        add("scenario.corrupt_unrepaired", "损坏块无邻块覆盖时列入不可信区间", ok,
            canonical_json(gap))

    if scenario == "checksum_failure_boundary":
        gap = next(
            (g for g in res["gap_records"] if g["seq_start"] == 4300 and g["seq_end"] == 4500),
            None,
        )
        ok = gap is not None and res["fragment"]["valid_count"] == 200
        add("scenario.corrupt_boundary_mix", "损坏块尾部缺口与相邻正常块拼接", ok,
            canonical_json(gap))

    return checks
