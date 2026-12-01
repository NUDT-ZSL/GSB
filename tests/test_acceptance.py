#!/usr/bin/env python3
"""组件验收脚本（无第三方测试框架依赖，可直接运行）。

运行：
    python3 tests/test_acceptance.py

覆盖验收要点：
- 独立参考核算的逐行 TopK 与偏移作为真值；
- 空行、全丢弃行、行长度悬殊样本的偏移衔接与越界检查；
- 平局置信度按观测编号升序裁决（含截断边界）；
- E_REF 缺失引用诊断、E_OFFSET 首偏离行定位；
- 布局校验对降序冲突/越界/倒退/空洞的检出；
- 参考比对输出首个差异行、字段名与两侧取值；
- 固定种子确定性与内容指纹复算；
- 端到端管线落盘文件与文件级参考交叉验证；
- 多组随机小样本的性质测试。
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import traceback

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from assoc_compress.builder import build_associations  # noqa: E402
from assoc_compress.generator import (  # noqa: E402
    GeneratorConfig,
    SurveyDataset,
    content_fingerprint,
    generate_survey,
    load_dataset,
    verify_data_dir,
    write_dataset,
)
from assoc_compress.operator import (  # noqa: E402
    check_ledger_monotonic,
    compress_associations,
    validate_compressed,
    verify_offset_ledger,
)
from assoc_compress.pipeline import run_pipeline  # noqa: E402
from assoc_compress.reference import compare_results, compute_reference, verify_dirs  # noqa: E402

FAILURES: list[tuple[str, str]] = []
CHECKS = 0


def check(condition: bool, label: str, detail: object = "") -> None:
    global CHECKS
    CHECKS += 1
    if condition:
        print(f"  PASS  {label}")
    else:
        print(f"  FAIL  {label} | {detail}")
        FAILURES.append((label, str(detail)))
        raise AssertionError(f"{label} | {detail}")


def _reference_kwargs(dataset: SurveyDataset) -> dict[str, np.ndarray]:
    return dict(
        feature_id=dataset.feature_id,
        cand_fid=dataset.cand_fid,
        cand_oid=dataset.cand_oid,
        cand_conf=dataset.cand_conf,
        obs_id=dataset.obs_id,
        obs_frame=dataset.obs_frame,
        frame_id=dataset.frame_id,
        frame_time=dataset.frame_time,
        row_topk=dataset.row_topk,
    )


def make_edge_dataset() -> SurveyDataset:
    """手工构造边界样本：6 行，含密集行/单行/空行/全丢弃行/平局对/截断平局。"""

    n_rows = 6
    feature_id = np.array([10, 20, 30, 40, 50, 60], dtype=np.int64)
    feature_code = np.array([f"FEAT-{value}" for value in feature_id], dtype="<U16")
    feature_xyz = np.zeros((n_rows, 3), dtype=np.float64)

    n_frames = 5
    frame_id = np.arange(n_frames, dtype=np.int64)
    frame_time = 1000.0 + frame_id.astype(np.float64)
    frame_xyz = np.zeros((n_frames, 3), dtype=np.float64)
    frame_quat = np.zeros((n_frames, 4), dtype=np.float64)
    frame_quat[:, 0] = 1.0

    n_obs = 40
    obs_id = np.arange(n_obs, dtype=np.int64)
    obs_frame = (obs_id % n_frames).astype(np.int64)
    obs_uv = np.zeros((n_obs, 2), dtype=np.float64)

    triples: list[tuple[int, int, float]] = []
    # 行0（fid=10）：25 条密集候选，置信度随 oid 严格递减。
    for oid in range(25):
        triples.append((10, oid, round(0.95 - oid * 0.01, 4)))
    # 行1（fid=20）：仅 1 条候选。
    triples.append((20, 30, 0.80))
    # 行2（fid=30）：无候选 -> 空行。
    # 行3（fid=40）：4 条候选但 keep_k=0 -> 全丢弃行。
    for oid, confidence in ((31, 0.9), (32, 0.8), (33, 0.7), (34, 0.6)):
        triples.append((40, oid, confidence))
    # 行4（fid=50）：两条等置信度候选，观测编号乱序给出。
    triples.append((50, 7, 0.9))
    triples.append((50, 3, 0.9))
    # 行5（fid=60）：3 条 0.9 平局（oid 1/2/9）卡在 TopK=2 的截断边界。
    for oid, confidence in ((5, 0.5), (2, 0.9), (9, 0.9), (1, 0.9), (11, 0.7), (13, 0.6)):
        triples.append((60, oid, confidence))

    structured = np.array(triples, dtype=[("fid", "i8"), ("oid", "i8"), ("conf", "f8")])
    cand_fid = structured["fid"].copy()
    cand_oid = structured["oid"].copy()
    cand_conf = structured["conf"].copy()
    # 原始散落布局按观测顺序排列。
    raw_order = np.lexsort((cand_fid, cand_oid))
    cand_fid = cand_fid[raw_order]
    cand_oid = cand_oid[raw_order]
    cand_conf = cand_conf[raw_order]

    row_topk = np.array([3, 3, 3, 0, 2, 2], dtype=np.int64)
    return SurveyDataset(
        config=GeneratorConfig(seed=1),
        feature_id=feature_id,
        feature_code=feature_code,
        feature_xyz=feature_xyz,
        frame_id=frame_id,
        frame_time=frame_time,
        frame_xyz=frame_xyz,
        frame_quat=frame_quat,
        obs_id=obs_id,
        obs_frame=obs_frame,
        obs_uv=obs_uv,
        cand_fid=cand_fid,
        cand_oid=cand_oid,
        cand_conf=cand_conf,
        row_topk=row_topk,
    )


def test_edge_sample() -> None:
    print("\n[1] 空行/全丢弃行/悬殊行长/平局截断边界")
    dataset = make_edge_dataset()
    build_result = build_associations(dataset)
    check(build_result.ok, "构建候选关联成功", [d.message for d in build_result.diagnostics])
    assoc = build_result.associations
    assert assoc is not None
    check(
        np.array_equal(assoc.row_counts, np.array([25, 1, 0, 4, 2, 6])),
        "每行候选总数 = [25,1,0,4,2,6]（含空行）",
        assoc.row_counts,
    )

    compression = compress_associations(assoc)
    check(
        compression.ok,
        "Torch 压缩成功且内置布局校验通过",
        [d.message for d in compression.diagnostics]
        + [anomaly.message for anomaly in compression.anomalies],
    )
    expected_offsets = np.array([0, 3, 4, 4, 4, 6, 8], dtype=np.int64)
    check(
        np.array_equal(compression.offsets, expected_offsets),
        "前缀偏移账本 = [0,3,4,4,4,6,8]",
        compression.offsets,
    )
    check(int(compression.offsets[-1]) == 8, "偏移总量等于全部保留候选数 8")

    for row in range(6):
        check(
            int(compression.offsets[row + 1] - compression.offsets[row])
            == int(compression.kept_counts[row]),
            f"行{row} 偏移区间长度 {compression.offsets[row + 1] - compression.offsets[row]} = 保留数 {compression.kept_counts[row]}",
        )
    check(
        compression.offsets[2] == compression.offsets[3] == compression.offsets[4] == 4,
        "空行(行2)与全丢弃行(行3)零长度区间连续衔接，无空洞",
        compression.offsets,
    )

    expected_kept_oids = {0: [0, 1, 2], 1: [30], 2: [], 3: [], 4: [3, 7], 5: [1, 2]}
    for row, expected_oids in expected_kept_oids.items():
        start, end = int(compression.offsets[row]), int(compression.offsets[row + 1])
        actual_oids = [int(value) for value in compression.comp_oid[start:end]]
        check(actual_oids == expected_oids, f"行{row} 压缩写入观测序列 = {expected_oids}", actual_oids)

    check(
        [int(v) for v in compression.comp_frame[0:3]] == [0, 1, 2],
        "行0 帧号由观测记录正确补全 [0,1,2]",
        compression.comp_frame[0:3],
    )
    check(
        [int(v) for v in compression.comp_frame[4:6]] == [3, 2],
        "行4 平局候选帧号随 oid 补全 [3,2]",
        compression.comp_frame[4:6],
    )
    check(compression.validation["ok"], "逐行降序/区间/引用校验无异常", compression.validation.get("first_conflict"))

    selection_row5 = {record["observation_id"]: record for record in compression.selection if record["row"] == 5}
    check(selection_row5[1]["selected"] and selection_row5[2]["selected"], "截断平局组 oid=1,2 按编号较小者入选")
    check(not selection_row5[9]["selected"], "截断平局组 oid=9 因观测编号较大被丢弃")
    check("tie" in selection_row5[9]["tie_basis"], "被截平局候选的选择记录含裁决依据", selection_row5[9]["tie_basis"])
    check(selection_row5[9]["selection"] == "dropped_rank_over_topk", "丢弃原因标记为 rank_over_topk")
    selection_row3 = {record["observation_id"]: record for record in compression.selection if record["row"] == 3}
    check(all(not record["selected"] and record["selection"] == "dropped_row_cap_zero" for record in selection_row3.values()),
          "全丢弃行4 条候选均标记 dropped_row_cap_zero")

    tie_keys = {(int(item["row"]), tuple(item["tied_observation_ids"])) for item in compression.tie_decisions}
    check((5, (1, 2, 9)) in tie_keys, "行5 平局裁决记录为 (1,2,9) 且已按 oid 升序", sorted(tie_keys))
    check((4, (3, 7)) in tie_keys, "行4 平局裁决记录为 (3,7)", sorted(tie_keys))

    check(
        np.array_equal(assoc.oid[compression.comp_src_pos], compression.comp_oid),
        "压缩槽位 source_pos 反查原始观测编号一致（Scatter 索引正确）",
    )
    check(
        bool(np.all(np.diff(compression.comp_conf[0:3]) <= 0)),
        "行0 压缩置信度保持降序",
        compression.comp_conf[0:3],
    )

    reference = compute_reference(**_reference_kwargs(dataset))
    check(np.array_equal(reference.offsets, expected_offsets), "独立参考偏移 = [0,3,4,4,4,6,8]", reference.offsets)
    check(
        reference.per_row[5]["kept_observation_ids"] == [1, 2],
        "独立参考行5 TopK = [1,2]（平局裁决一致）",
        reference.per_row[5]["kept_observation_ids"],
    )
    check_result = compare_results(
        reference,
        compression.offsets,
        compression.comp_oid,
        comp_frame=compression.comp_frame,
        comp_conf=compression.comp_conf,
        comp_time=compression.comp_time,
        comp_row=compression.comp_row,
    )
    check(check_result.ok, "独立参考与压缩表逐行逐字段比对一致", check_result.first_mismatch)


def test_reference_errors() -> None:
    print("\n[2] E_REF 缺失地物/观测/帧引用诊断")
    dataset = make_edge_dataset()
    dataset.cand_fid = np.concatenate([dataset.cand_fid, np.array([999, 10], dtype=np.int64)])
    dataset.cand_oid = np.concatenate([dataset.cand_oid, np.array([0, 9999], dtype=np.int64)])
    dataset.cand_conf = np.concatenate([dataset.cand_conf, np.array([0.5, 0.5], dtype=np.float64)])
    result = build_associations(dataset)
    check(not result.ok and result.error_code == "E_REF", "含缺失引用时返回 E_REF")
    details = result.diagnostics[0].details
    check(999 in details["missing_feature_ids"], "诊断 details 给出缺失地物编号 999", details)
    check(9999 in details["missing_observation_ids"], "诊断 details 给出缺失观测编号 9999", details)

    dataset2 = make_edge_dataset()
    dataset2.obs_frame = dataset2.obs_frame.copy()
    dataset2.obs_frame[0] = 77
    result2 = build_associations(dataset2)
    check(
        result2.error_code == "E_REF"
        and 77 in result2.diagnostics[0].details["missing_frame_ids"],
        "观测引用缺失帧时 E_REF 诊断给出帧号 77",
        result2.diagnostics[0].details if result2.diagnostics else None,
    )


def test_offset_errors() -> None:
    print("\n[3] E_OFFSET 账本不一致定位首个偏离行")
    dataset = make_edge_dataset()
    compression = compress_associations(build_associations(dataset).associations)
    good = verify_offset_ledger(compression.offsets, compression.kept_counts)
    check(good["ok"], "正确账本通过 E_OFFSET 校验")

    bad_offsets = compression.offsets.copy()
    bad_offsets[3] += 1
    bad_check = verify_offset_ledger(bad_offsets, compression.kept_counts)
    check(
        (not bad_check["ok"]) and bad_check["code"] == "E_OFFSET" and bad_check["first_row"] == 3,
        "篡改 offsets[3] 后返回 E_OFFSET 且首个偏离行=3",
        bad_check,
    )

    regression = check_ledger_monotonic(
        np.array([0, 3, 2, 4], dtype=np.int64),
        np.array([3, 2, 2], dtype=np.int64),
        row_fids=np.array([10, 20, 30], dtype=np.int64),
    )
    check(
        any(item.kind == "offset_regression" and item.row == 1 for item in regression),
        "检出相邻偏移倒退 offset_regression@row1 并带地物编号",
        [item.to_dict() for item in regression],
    )

    hole = check_ledger_monotonic(
        np.array([0, 2, 5], dtype=np.int64),
        np.array([2, 2], dtype=np.int64),
        row_fids=np.array([10, 20], dtype=np.int64),
    )
    check(
        any(item.kind == "offset_hole" and item.row == 1 for item in hole),
        "检出偏移空洞 offset_hole@row1",
        [item.to_dict() for item in hole],
    )

    out_of_bounds = check_ledger_monotonic(
        np.array([0, 2, 4], dtype=np.int64),
        np.array([2, 2], dtype=np.int64),
        table_len=3,
    )
    check(
        any(item.kind == "index_out_of_bounds" for item in out_of_bounds),
        "检出偏移越界 index_out_of_bounds",
        [item.to_dict() for item in out_of_bounds],
    )


def test_layout_validation_detects_conflicts() -> None:
    print("\n[4] 写入后布局校验定位首个冲突位置")
    dataset = make_edge_dataset()
    assoc = build_associations(dataset).associations
    compression = compress_associations(assoc)

    bad_conf = compression.comp_conf.copy()
    bad_conf[0], bad_conf[1] = bad_conf[1], bad_conf[0]
    report = validate_compressed(
        offsets=compression.offsets,
        kept_counts=compression.kept_counts,
        row_fids=assoc.feature_id,
        comp_row=compression.comp_row,
        comp_fid=compression.comp_fid,
        comp_oid=compression.comp_oid,
        comp_frame=compression.comp_frame,
        comp_conf=bad_conf,
        n_obs=int(assoc.obs_id.shape[0]),
        n_frames=int(assoc.frame_id.shape[0]),
    )
    check(not report["ok"], "交换行0置信度后校验失败")
    first = report["first_conflict"]
    check(
        first is not None and first["kind"] == "conf_not_descending" and first["position"] == 0,
        "首个冲突类型 conf_not_descending 且位置=槽位0",
        first,
    )
    check(10 in report["anomaly_feature_ids"], "异常清单携带对应地物编号 10", report["anomaly_feature_ids"])

    bad_oid = compression.comp_oid.copy()
    bad_oid[4], bad_oid[5] = bad_oid[5], bad_oid[4]  # 行4 平局对顺序颠倒
    report_tie = validate_compressed(
        offsets=compression.offsets,
        kept_counts=compression.kept_counts,
        row_fids=assoc.feature_id,
        comp_row=compression.comp_row,
        comp_fid=compression.comp_fid,
        comp_oid=bad_oid,
        comp_frame=compression.comp_frame,
        comp_conf=compression.comp_conf,
        n_obs=int(assoc.obs_id.shape[0]),
        n_frames=int(assoc.frame_id.shape[0]),
    )
    check(
        any(item["kind"] == "tie_order_violation" for item in report_tie["anomalies"]),
        "平局次序颠倒检出 tie_order_violation",
        [item["kind"] for item in report_tie["anomalies"]],
    )


def test_reference_reports_first_mismatch() -> None:
    print("\n[5] 参考比对输出首个差异行/字段/两侧取值")
    dataset = make_edge_dataset()
    compression = compress_associations(build_associations(dataset).associations)
    reference = compute_reference(**_reference_kwargs(dataset))

    bad_oid = compression.comp_oid.copy()
    bad_oid[6] = 42  # 行5 第一个保留槽位期望 oid=1
    check_result = compare_results(
        reference, compression.offsets, bad_oid,
        comp_frame=compression.comp_frame, comp_conf=compression.comp_conf,
        comp_time=compression.comp_time, comp_row=compression.comp_row,
    )
    mismatch = check_result.first_mismatch
    check(
        not check_result.ok
        and mismatch["row"] == 5
        and mismatch["field"] == "observation_id[0]"
        and mismatch["expected"] == 1
        and mismatch["actual"] == 42,
        "首个差异 = 行5 / observation_id[0] / 期望1 实际42",
        mismatch,
    )

    bad_offsets = compression.offsets.copy()
    bad_offsets[1] += 1
    check_result_offset = compare_results(
        reference, bad_offsets, compression.comp_oid,
        comp_frame=compression.comp_frame, comp_conf=compression.comp_conf,
        comp_time=compression.comp_time, comp_row=compression.comp_row,
    )
    mismatch_offset = check_result_offset.first_mismatch
    check(
        not check_result_offset.ok and "offsets[1]" == mismatch_offset["field"],
        "偏移不一致时优先报告 offsets[1] 字段与两侧值",
        mismatch_offset,
    )


def test_determinism_fingerprint_and_pipeline() -> None:
    print("\n[6] 固定种子确定性、内容指纹与端到端管线")
    tmp_dir = tempfile.mkdtemp(prefix="assoc_compress_accept_")
    config = GeneratorConfig(seed=20261202)
    first = generate_survey(config)
    second = generate_survey(config)
    check(
        content_fingerprint(first)["fingerprint"] == content_fingerprint(second)["fingerprint"],
        "同配置同种子两次生成内容指纹完全一致",
    )
    other = generate_survey(GeneratorConfig(seed=20261203))
    check(
        content_fingerprint(other)["fingerprint"] != content_fingerprint(first)["fingerprint"],
        "不同种子产出不同指纹",
    )

    data_dir = os.path.join(tmp_dir, "data")
    write_dataset(first, data_dir)
    verify = verify_data_dir(data_dir)
    check(verify["ok"], "落盘数据指纹可独立复算通过", verify)

    loaded = load_dataset(data_dir)
    loaded.cand_conf = loaded.cand_conf.copy()
    loaded.cand_conf[0] += 0.01
    saved_fingerprint = json.load(open(os.path.join(data_dir, "fingerprint.json"), encoding="utf-8"))
    check(
        content_fingerprint(loaded)["fingerprint"] != saved_fingerprint["fingerprint"],
        "输入数组被改动后复算指纹变化（可发现输入篡改）",
    )

    out_dir = os.path.join(tmp_dir, "outputs")
    report = run_pipeline(
        config=GeneratorConfig(seed=20261202),
        data_dir=data_dir,
        out_dir=out_dir,
        print_summary=False,
    )
    check(report["overall_ok"], "端到端管线 overall_ok",
          report.get("error_code") or report.get("reference_check"))
    for name in ("survey_data.npz", "generator_config.json", "fingerprint.json"):
        check(os.path.exists(os.path.join(data_dir, name)), f"数据文件 {name} 已写出")
    for name in (
        "compressed_assoc.npz", "offset_ledger.npz", "row_ledger.csv",
        "kept_associations.csv", "dropped_candidates.csv", "selection_records.csv",
        "tie_decisions.json", "build_report.json", "reference_check.json",
        "continuity_metrics.json", "row_length_distribution.json",
    ):
        check(os.path.exists(os.path.join(out_dir, name)), f"产物文件 {name} 已写出")

    reference_check = report["reference_check"]
    check(reference_check["ok"], "管线内文件级独立参考核对通过", reference_check.get("first_mismatch"))
    totals = report["totals"]
    check(
        totals["empty_rows"] >= 3 and totals["fully_dropped_rows"] >= 2 and totals["truncated_rows"] >= 1,
        "默认合成样本包含空行/全丢弃行/截断行",
        totals,
    )
    check(report["layout_validation"]["ok"], "默认样本布局校验全部通过",
          report["layout_validation"].get("first_conflict"))
    check(report["fingerprint_verify"]["ok"], "管线指纹复算通过")

    recheck = verify_dirs(data_dir, out_dir)
    check(recheck["ok"], "测试进程再次从落盘文件独立核算核对通过", recheck.get("first_mismatch"))

    report_path = os.path.join(out_dir, "build_report.json")
    with open(report_path, encoding="utf-8") as handle:
        saved_report = json.load(handle)
    check(saved_report["overall_ok"] is True, "build_report.json 记录 overall_ok=true")
    check(len(saved_report["row_table"]) == 48, "账本包含全部 48 个地物行（含空行）")


def make_random_dataset(seed: int) -> SurveyDataset:
    rng = np.random.default_rng(seed)
    n_rows = int(rng.integers(1, 13))
    n_frames = int(rng.integers(1, 7))
    n_obs = int(rng.integers(1, 40))
    feature_id = np.arange(n_rows, dtype=np.int64)
    feature_code = np.array([f"R{index}" for index in range(n_rows)], dtype="<U8")
    frame_id = np.arange(n_frames, dtype=np.int64)
    frame_time = 10.0 + frame_id.astype(np.float64)
    frame_xyz = np.zeros((n_frames, 3), dtype=np.float64)
    frame_quat = np.zeros((n_frames, 4), dtype=np.float64)
    frame_quat[:, 0] = 1.0
    obs_id = np.arange(n_obs, dtype=np.int64)
    obs_frame = rng.integers(0, n_frames, size=n_obs).astype(np.int64)
    obs_uv = rng.uniform(0.0, 1.0, size=(n_obs, 2))
    row_topk = rng.integers(0, 7, size=n_rows).astype(np.int64)

    fid_parts: list[np.ndarray] = []
    oid_parts: list[np.ndarray] = []
    conf_parts: list[np.ndarray] = []
    for row in range(n_rows):
        count = int(rng.integers(0, min(20, n_obs) + 1))
        if count == 0:
            continue
        sampled_oid = rng.choice(n_obs, size=count, replace=False).astype(np.int64)
        confidence = rng.uniform(0.0, 1.0, size=count).astype(np.float64)
        if count >= 3 and bool(rng.random() < 0.5):
            confidence[:2] = 0.5
        fid_parts.append(np.full(count, row, dtype=np.int64))
        oid_parts.append(sampled_oid)
        conf_parts.append(confidence)

    if fid_parts:
        cand_fid = np.concatenate(fid_parts)
        cand_oid = np.concatenate(oid_parts)
        cand_conf = np.concatenate(conf_parts)
        order = np.lexsort((cand_fid, cand_oid))
        cand_fid = cand_fid[order]
        cand_oid = cand_oid[order]
        cand_conf = cand_conf[order]
    else:
        cand_fid = np.zeros(0, dtype=np.int64)
        cand_oid = np.zeros(0, dtype=np.int64)
        cand_conf = np.zeros(0, dtype=np.float64)

    return SurveyDataset(
        config=GeneratorConfig(seed=seed),
        feature_id=feature_id,
        feature_code=feature_code,
        feature_xyz=np.zeros((n_rows, 3), dtype=np.float64),
        frame_id=frame_id,
        frame_time=frame_time,
        frame_xyz=frame_xyz,
        frame_quat=frame_quat,
        obs_id=obs_id,
        obs_frame=obs_frame,
        obs_uv=obs_uv,
        cand_fid=cand_fid,
        cand_oid=cand_oid,
        cand_conf=cand_conf,
        row_topk=row_topk,
    )


def test_randomized_property() -> None:
    print("\n[7] 多组随机样本性质测试（随机行数/帧数/观测数/TopK/平局/全空）")
    for seed in range(100, 108):
        dataset = make_random_dataset(seed)
        build_result = build_associations(dataset)
        if not check(build_result.ok, f"seed={seed} 构建成功", build_result.diagnostics):
            continue
        compression = compress_associations(build_result.associations)
        check(compression.ok, f"seed={seed} 压缩与布局校验通过",
              [d.message for d in compression.diagnostics] + [a.message for a in compression.anomalies])
        reference = compute_reference(**_reference_kwargs(dataset))
        check(
            np.array_equal(compression.offsets, reference.offsets),
            f"seed={seed} 算子偏移与独立参考完全一致",
            f"op={compression.offsets} ref={reference.offsets}",
        )
        check_result = compare_results(
            reference, compression.offsets, compression.comp_oid,
            comp_frame=compression.comp_frame, comp_conf=compression.comp_conf,
            comp_time=compression.comp_time, comp_row=compression.comp_row,
        )
        check(check_result.ok, f"seed={seed} 全字段比对一致", check_result.first_mismatch)
        check(
            np.array_equal(
                build_result.associations.oid[compression.comp_src_pos],
                compression.comp_oid,
            ),
            f"seed={seed} Scatter 源索引映射正确",
        )


def main() -> int:
    tmp_dir = tempfile.mkdtemp(prefix="assoc_compress_accept_")
    print(f"验收临时目录: {tmp_dir}")
    scenarios = [
        ("edge_sample", test_edge_sample),
        ("eref", test_reference_errors),
        ("eoffset", test_offset_errors),
        ("layout_validation", test_layout_validation_detects_conflicts),
        ("reference_mismatch", test_reference_reports_first_mismatch),
        ("determinism_pipeline", test_determinism_fingerprint_and_pipeline),
        ("randomized_property", test_randomized_property),
    ]
    for name, scenario in scenarios:
        try:
            scenario()
        except Exception:  # noqa: BLE001 - 验收脚本需要汇总全部场景
            print(f"\n[EXCEPTION] 场景 {name} 抛出未捕获异常:")
            traceback.print_exc()
            FAILURES.append((name, "uncaught exception"))

    print("\n" + "=" * 78)
    print(f"检查项合计 {CHECKS} 个，失败 {len(FAILURES)} 个")
    if FAILURES:
        for label, detail in FAILURES:
            print(f"FAILED: {label} :: {detail}")
        print("ACCEPTANCE: FAIL")
        return 1
    print("ALL ACCEPTANCE CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
