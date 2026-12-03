#!/usr/bin/env python3
"""End-to-end acceptance checks for the road-inspection completion workbench.

Covers the task acceptance criteria:
  1. deterministic generator byte-identical regeneration + independent truth
  2. diff/sharpness gap localization + short/long branch routing
  3. appearance + flow feature fusion with saved weights/summary
  4. fixed-step latent propagation, decoding, range & boundary continuity
  5. flow-direction + texture scoring, flagged frames, independent flow check
  6. same-seed re-execution consistency and first-mismatch localization
  7. persistent index + query by original video time
  8. business error codes for illegal masks / missing refs / missing branch params

Run:  python3 scripts/acceptance.py
Exit code 0 means every check passed.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
import tempfile
import traceback
from functools import partial
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import DEFAULT_SEED, INDEX_PATH, CompletionParams  # noqa: E402
from app.detect import DetectedSegment, detect_gaps  # noqa: E402
from app.errors import BusinessError  # noqa: E402
from app.features import build_background  # noqa: E402
from app.flow import lucas_kanade_flow  # noqa: E402
from app.generator import generate_bundle  # noqa: E402
from app.masking import validate_intervals  # noqa: E402
from app.pipeline import (  # noqa: E402
    crosscheck_against_reference,
    run_completion_once,
    run_inspection,
    reverify_segment,
    truth_motion_deviation,
)
from app.reference_flow import block_match_flow  # noqa: E402
from app.score import compare_completions, score_completion  # noqa: E402
from app.store import IndexStore, load_completed_frames, load_dataset_bundle  # noqa: E402


CHECKS: list[dict[str, object]] = []
FAILURES: list[str] = []


def check(name: str, condition: bool, detail: object = "") -> None:
    status = "PASS" if condition else "FAIL"
    CHECKS.append({"name": name, "status": status, "detail": str(detail)[:500]})
    print(f"[{status}] {name}" + (f" -- {detail}" if detail and not condition else ""))
    if not condition:
        FAILURES.append(f"{name}: {detail}")


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def expect_code(code: str, fn, *args, **kwargs) -> BusinessError | None:
    try:
        fn(*args, **kwargs)
    except BusinessError as exc:
        check(f"业务错误码 {code}", exc.code == code, f"got {exc.code}: {exc.message}")
        return exc
    except Exception as exc:  # noqa: BLE001
        check(f"业务错误码 {code} (BusinessError)", False, f"unexpected {type(exc).__name__}: {exc}")
        return None
    check(f"业务错误码 {code}", False, "no exception raised")
    return None


def main() -> int:
    params = CompletionParams(seed=DEFAULT_SEED).validate()
    store = IndexStore()

    # ------------------------------------------------------------------ #
    # 1. Deterministic generator + independent truth file
    # ------------------------------------------------------------------ #
    dir_a = Path(tempfile.mkdtemp(prefix="gsb_gen_a_"))
    dir_b = Path(tempfile.mkdtemp(prefix="gsb_gen_b_"))
    try:
        bundle_a = generate_bundle(out_dir=dir_a, scenario="demo", seed=DEFAULT_SEED)
        bundle_b = generate_bundle(out_dir=dir_b, scenario="demo", seed=DEFAULT_SEED)
        identical = {}
        for filename in ("frames.npy", "mask.npy", "truth.json", "meta.json"):
            identical[filename] = sha256_file(dir_a / filename) == sha256_file(dir_b / filename)
        check("同种子两次生成帧/掩码/真值逐字节一致", all(identical.values()), identical)

        truth = bundle_a["truth"]
        truth_gaps = truth["gaps"]
        check(
            "真值文件记录每段起止帧号与真实运动向量",
            all(
                {"start_frame", "end_frame", "length", "motion_vector"} <= set(g)
                and g["motion_vector"] is not None
                and {"dx", "dy"} <= set(g["motion_vector"])
                for g in truth_gaps
            ),
            json.dumps(truth_gaps, ensure_ascii=False)[:400],
        )

        # The canonical demo dataset used by the rest of the acceptance.
        demo = generate_bundle(scenario="demo", seed=DEFAULT_SEED)
        demo_id = demo["dataset_id"]

        # Truth file must not be referenced by the computation modules.
        forbidden = ["truth.json", "truth_path", "load_truth", "read_truth"]
        leaked = []
        for module in ("detect.py", "features.py", "fuse.py", "score.py", "store.py", "pipeline.py"):
            text = (ROOT / "app" / module).read_text(encoding="utf-8")
            for token in forbidden:
                if token in text and module != "pipeline.py":
                    leaked.append(f"{module}:{token}")
            if module == "pipeline.py" and '"truth.json"' in text:
                leaked.append("pipeline.py:truth.json")
        check("真值文件不参与定位与补全计算", not leaked, leaked)
    finally:
        shutil.rmtree(dir_a, ignore_errors=True)
        shutil.rmtree(dir_b, ignore_errors=True)

    # ------------------------------------------------------------------ #
    # 2. Localization + branch routing on short/long samples
    # ------------------------------------------------------------------ #
    demo_report = run_inspection(demo_id, params=params, store=store)
    check("demo 巡检状态 completed", demo_report["status"] == "completed", demo_report["status"])
    completed_by_key = {
        (c["start_frame"], c["end_frame"]): c for c in demo_report["completed"]
    }
    check("demo 定位出两个缺帧段", len(demo_report["completed"]) == 2,
          [c["segment_id"] for c in demo_report["completed"]])
    short_info = completed_by_key.get((7, 8))
    long_info = completed_by_key.get((22, 27))
    check("短缺段 [7,8] 走 short 分支 step=1",
          short_info is not None and short_info["branch"] == "short" and short_info["step_used"] == 1.0,
          short_info)
    check("长缺帧段 [22,27] 走 long 分支 step=2",
          long_info is not None and long_info["branch"] == "long" and long_info["step_used"] == 2.0,
          long_info)

    demo_records = {r["original_interval"]["start_frame"]: r for r in store.all_records(dataset_id=demo_id)}
    short_rec = demo_records[7]
    long_rec = demo_records[22]
    check("参考帧编号为前后各 2 帧",
          short_rec["detection"]["before_refs"] == [5, 6]
          and short_rec["detection"]["after_refs"] == [9, 10]
          and long_rec["detection"]["before_refs"] == [20, 21]
          and long_rec["detection"]["after_refs"] == [28, 29])
    check("检测使用帧间差与拉普拉斯清晰度且边界被分数确认",
          short_rec["detection"]["score_confirmed"] is True
          and "sharpness_at_start" in short_rec["detection"]["evidence"]
          and len(demo_report["detection"]["sharpness"]) == 36)

    # Independent truth interval agreement.
    truth_intervals = {(g["start_frame"], g["end_frame"]) for g in truth_gaps}
    detected_intervals = set(completed_by_key)
    check("检测区间与真值起止帧号完全一致", truth_intervals == detected_intervals,
          f"truth={truth_intervals} detected={detected_intervals}")

    short_ds = generate_bundle(scenario="short", seed=DEFAULT_SEED)
    short_rep = run_inspection(short_ds["dataset_id"], params=params, store=store)
    check("short 样本分支为 short",
          len(short_rep["completed"]) == 1 and short_rep["completed"][0]["branch"] == "short",
          short_rep["completed"])
    long_ds = generate_bundle(scenario="long", seed=DEFAULT_SEED)
    long_rep = run_inspection(long_ds["dataset_id"], params=params, store=store)
    check("long 样本分支为 long",
          len(long_rep["completed"]) == 1 and long_rep["completed"][0]["branch"] == "long"
          and long_rep["completed"][0]["step_used"] == 2.0,
          long_rep["completed"])
    stress_ds = generate_bundle(scenario="turn_stress", seed=DEFAULT_SEED)
    stress_rep = run_inspection(stress_ds["dataset_id"], params=params, store=store)

    # ------------------------------------------------------------------ #
    # 3. Appearance + motion fusion latent
    # ------------------------------------------------------------------ #
    for rec, label in ((short_rec, "short"), (long_rec, "long")):
        fusion = rec["fusion"]
        check(f"[{label}] 保存业务权重",
              fusion["weights"] == {"appearance": 0.6, "motion": 0.4}, fusion["weights"])
        check(f"[{label}] 潜变量摘要可重复（维度/校验和）",
              fusion["latent_dim"] == 28 and len(fusion["latent_checksum"]) == 16
              and len(fusion["latent_vector"]) == 28, fusion["latent_dim"])
        check(f"[{label}] 外观描述维度=512（分块颜色直方图384+梯度方向128）",
              fusion["appearance_summary"]["descriptor_dim"] == 512)
        motion = fusion["motion_summary"]
        check(f"[{label}] 融合包含前后/跨缺帧光流与融合速度",
              all(k in motion for k in ("v_before", "v_after", "v_cross", "v_fused"))
              and "dx" in motion["v_fused"])

    meta_demo, frames_demo, mask_demo = load_dataset_bundle(demo_id)
    seg_long = DetectedSegment(
        index=1, start=22, end=27, length=6,
        before_refs=[20, 21], after_refs=[28, 29], branch="long", step=2.0,
    )
    bg_demo = build_background(frames_demo, mask_demo, seed=DEFAULT_SEED)
    pass_a = run_completion_once(frames_demo, mask_demo, seg_long, params,
                                 flow_fn=partial(lucas_kanade_flow, levels=3, window=11),
                                 background=bg_demo)
    pass_b = run_completion_once(frames_demo, mask_demo, seg_long, params,
                                 flow_fn=partial(lucas_kanade_flow, levels=3, window=11),
                                 background=bg_demo)
    check("同一缺帧段潜变量可重复计算（校验和一致）",
          pass_a["latent"]["latent_checksum"] == pass_b["latent"]["latent_checksum"]
          and np.array_equal(pass_a["latent"]["latent_vector"], pass_b["latent"]["latent_vector"]))

    # ------------------------------------------------------------------ #
    # 4. Step propagation + decoding + range / boundary continuity
    # ------------------------------------------------------------------ #
    for rec, label, expected_keys in (
        (short_rec, "short", [0.0, 1.0, 2.0]),
        (long_rec, "long", [0.0, 2.0, 4.0, 6.0]),
    ):
        s = rec["original_interval"]["start_frame"]
        e = rec["original_interval"]["end_frame"]
        completed = load_completed_frames(rec["segment_id"])
        check(f"[{label}] 补全帧形状/类型正确",
              completed.shape == (e - s + 1, 128, 160, 3) and completed.dtype == np.uint8,
              completed.shape)
        check(f"[{label}] 像素值落在原视频取值范围",
              rec["pixel_range"]["within_original_range"] is True
              and rec["pixel_range"]["within_uint8"] is True, rec["pixel_range"])
        check(f"[{label}] 固定步长推移调度正确",
              rec["propagation"]["key_times"] == expected_keys,
              rec["propagation"]["key_times"])
        check(f"[{label}] 前后边界像素连续（静态区域 MAE 接近 0）",
              rec["boundary_continuity"]["boundary_continuity_ok"] is True
              and rec["boundary_continuity"]["junction_before_static_mae"] < 0.05
              and rec["boundary_continuity"]["junction_after_static_mae"] < 0.05,
              rec["boundary_continuity"])
        clean = demo["clean_frames"] if label in ("short", "long") else None
        if label == "short":
            exact = np.array_equal(completed, clean[s:e + 1])
            check("[short] 补全帧与确定性真值渲染逐像素一致", exact)
        if label == "long":
            exact = np.array_equal(completed, clean[s:e + 1])
            check("[long] 补全帧与确定性真值渲染逐像素一致", exact)

    # ------------------------------------------------------------------ #
    # 5. Scoring, anomaly flags, independent optical-flow cross-check
    # ------------------------------------------------------------------ #
    for rec, label in ((short_rec, "short"), (long_rec, "long")):
        check(f"[{label}] 线性样本裁决为可信且无异常帧",
              rec["verdict"] == "pass" and rec["anomaly_frames"] == [],
              (rec["verdict"], rec["anomaly_frames"]))
        check(f"[{label}] 输出逐帧评分字段完整",
              len(rec["scores"]) == rec["original_interval"]["length"]
              and all({"flow_direction", "texture", "anomaly", "global_frame"} <= set(s)
                      for s in rec["scores"]))
        cc = rec["flow_crosscheck"]
        check(f"[{label}] 独立参考光流逐帧比对核准通过",
              cc["approved"] is True and len(cc["per_frame"]) == rec["original_interval"]["length"]
              and cc["flow_flag_mismatch_frames"] == []
              and cc["max_abs_angle_diff_deg"] <= 5.0,
              f"maxdiff={cc['max_abs_angle_diff_deg']} mismatch={cc['flow_flag_mismatch_frames']}")

    # Fresh independent cross-check invocation (not just stored result).
    fresh_cc = crosscheck_against_reference(
        frames_demo, mask_demo, seg_long, params,
        load_completed_frames(long_rec["segment_id"]),
        long_rec["scores"], bg_demo,
    )
    check("验收脚本独立调用参考光流重算评分并逐帧一致",
          fresh_cc["approved"] and fresh_cc["max_abs_angle_diff_deg"] <= 5.0,
          fresh_cc["max_abs_angle_diff_deg"])

    # Truth motion vector check using the independent block-matching flow.
    for rec, truth_gap in ((short_rec, truth_gaps[0]), (long_rec, truth_gaps[1])):
        s = rec["original_interval"]["start_frame"]
        e = rec["original_interval"]["end_frame"]
        seg = DetectedSegment(0, s, e, e - s + 1,
                               rec["detection"]["before_refs"], rec["detection"]["after_refs"])
        deviation = truth_motion_deviation(
            frames_demo, mask_demo, seg, load_completed_frames(rec["segment_id"]),
            truth_gap["motion_vector"],
            flow_fn=partial(block_match_flow, search_radius=10, block_radius=8),
            seed=DEFAULT_SEED,
        )
        check(f"真值运动向量核对 [{s},{e}] 光流偏差 <=0.5px",
              deviation["max_pixel_deviation"] <= 0.5,
              f"max={deviation['max_pixel_deviation']} mean={deviation['mean_pixel_deviation']}")

    # Stress sample: turning block inside a long gap must be flagged suspicious.
    stress_rec = store.all_records(dataset_id=stress_ds["dataset_id"])[0]
    check("转向压力样本被裁决为可疑并标出异常帧",
          stress_rec["verdict"] == "suspicious" and stress_rec["anomaly_frames"] == [14, 20],
          (stress_rec["verdict"], stress_rec["anomaly_frames"]))
    check("压力样本两种光流实现异常标记一致",
          stress_rec["flow_crosscheck"]["flow_flag_mismatch_frames"] == []
          and stress_rec["flow_crosscheck"]["approved"] is True)

    # Negative control: a corrupted completed frame must be caught.
    corrupted = load_completed_frames(long_rec["segment_id"]).copy()
    rng_noise = np.random.default_rng(20261204)
    corrupted[0] = np.clip(
        corrupted[0].astype(np.int16) + rng_noise.integers(-140, 140, size=corrupted[0].shape),
        0, 255,
    ).astype(np.uint8)
    corrupt_seg = DetectedSegment(
        index=1, start=22, end=27, length=6,
        before_refs=[20, 21], after_refs=[28, 29], branch="long", step=2.0,
    )
    corrupt_result = score_completion(
        frames_demo, mask_demo, corrupt_seg, corrupted, params,
        partial(lucas_kanade_flow, levels=3, window=11), bg_demo,
    )
    check("篡改补全帧会被评分器定位为异常（负对照）",
          22 in corrupt_result.anomaly_frames and corrupt_result.verdict == "suspicious",
          corrupt_result.anomaly_frames)

    # ------------------------------------------------------------------ #
    # 6. Reproducibility + first-mismatch localization
    # ------------------------------------------------------------------ #
    for rec, label in ((short_rec, "short"), (long_rec, "long"), (stress_rec, "stress")):
        check(f"[{label}] 内置双次补全逐项一致",
              rec["reproducibility"]["consistent"] is True
              and rec["reproducibility"]["first_mismatch_frame"] is None,
              rec["reproducibility"].get("summary"))

    reverify = reverify_segment(long_rec["segment_id"], store=store)
    check("相同种子与参数再次执行补全（reverify）一致",
          reverify["comparison"]["consistent"] is True
          and reverify["comparison"]["first_mismatch_frame"] is None,
          reverify["comparison"].get("summary"))

    shape = (2, 128, 160, 3)
    first = np.zeros(shape, dtype=np.uint8)
    second = np.zeros(shape, dtype=np.uint8)
    second[1] = 255
    mismatch = compare_completions(
        start_frame=100, completed_a=first, scores_a=[{"anomaly": False}, {"anomaly": False}],
        anomalies_a=[], completed_b=second,
        scores_b=[{"anomaly": False}, {"anomaly": False}], anomalies_b=[],
    )
    check("不一致时定位到首个不一致帧号并给出差异摘要",
          mismatch["consistent"] is False and mismatch["first_mismatch_frame"] == 101
          and mismatch["mismatch_kind"] == "pixels" and mismatch["details"],
          mismatch)

    # ------------------------------------------------------------------ #
    # 7. Persistent index + time query
    # ------------------------------------------------------------------ #
    check("索引文件持久化在仓库 data/index/completion_index.json",
          INDEX_PATH.exists() and json.loads(INDEX_PATH.read_text(encoding="utf-8"))["segments"])
    q_short = store.query_by_time(time_sec=0.75)
    q_long_time = store.query_by_time(time_sec=2.3)
    q_long_frame = store.query_by_time(frame=25)
    check("按原视频时刻 0.75s 查到短缺段全部记录",
          any(r["segment_id"] == short_rec["segment_id"] for r in q_short)
          and "scores" in q_short[0] and "params_snapshot" in q_short[0],
          [r["segment_id"] for r in q_short])
    check("按原视频时刻 2.3s / 帧 25 查到长缺帧段",
          any(r["segment_id"] == long_rec["segment_id"] for r in q_long_time)
          and any(r["segment_id"] == long_rec["segment_id"] for r in q_long_frame),
          ([r["segment_id"] for r in q_long_time], [r["segment_id"] for r in q_long_frame]))

    # HTTP-level checks through FastAPI TestClient.
    from fastapi.testclient import TestClient
    from app.main import app

    client = TestClient(app)
    health = client.get("/api/v1/health")
    check("HTTP /api/v1/health 200", health.status_code == 200 and health.json()["status"] == "ok",
          health.text[:200])
    idx_resp = client.get("/api/v1/index")
    check("HTTP GET /api/v1/index 返回持久化索引",
          idx_resp.status_code == 200 and idx_resp.json()["count"] >= 4)
    at_time = client.get("/api/v1/segments/at-time", params={"time_sec": 0.8})
    check("HTTP 按时刻查询补全段",
          at_time.status_code == 200 and at_time.json()["match_count"] >= 1, at_time.text[:200])
    seg_resp = client.get(f"/api/v1/segments/{long_rec['segment_id']}")
    check("HTTP GET 单个补全段全部记录",
          seg_resp.status_code == 200 and seg_resp.json()["segment_id"] == long_rec["segment_id"])
    rev_resp = client.post(f"/api/v1/segments/{long_rec['segment_id']}/reverify")
    check("HTTP reverify 端点返回一致结论",
          rev_resp.status_code == 200 and rev_resp.json()["comparison"]["consistent"] is True,
          rev_resp.text[:300])
    not_found = client.get("/api/v1/segments/seg_does_not_exist")
    check("未知补全段返回 SEGMENT_NOT_FOUND",
          not_found.status_code == 404 and not_found.json()["error"]["code"] == "SEGMENT_NOT_FOUND",
          not_found.text[:200])

    # ------------------------------------------------------------------ #
    # 8. Illegal mask / insufficient refs / missing branch params
    # ------------------------------------------------------------------ #
    expect_code("MASK_INTERVAL_OVERLAP", validate_intervals, 36, [[7, 8], [7, 9]])
    expect_code("MASK_INTERVAL_REVERSED", validate_intervals, 36, [[9, 7]])
    expect_code("MASK_FRAME_OUT_OF_RANGE", validate_intervals, 36, [[0, 36]])
    expect_code("MASK_FRAME_OUT_OF_RANGE", validate_intervals, 36, [[-1, 3]])
    expect_code("MASK_INVALID_FORMAT", validate_intervals, 36, [[1]])

    # HTTP error envelope for illegal mask generation.
    before_bytes = INDEX_PATH.read_bytes() if INDEX_PATH.exists() else b""
    bad_overlap = client.post("/api/v1/datasets/generate", json={
        "seed": DEFAULT_SEED, "scenario": "demo", "gaps": [{"start": 7, "end": 8}, {"start": 8, "end": 10}]
    })
    check("HTTP 非法重叠掩码返回业务错误码且不写索引",
          bad_overlap.status_code == 422
          and bad_overlap.json()["error"]["code"] == "MASK_INTERVAL_OVERLAP"
          and (INDEX_PATH.read_bytes() if INDEX_PATH.exists() else b"") == before_bytes,
          bad_overlap.text[:300])
    bad_rev = client.post("/api/v1/masks/validate", json={"n_frames": 20, "intervals": [[5, 2]]})
    check("HTTP 掩码校验端点拒绝颠倒区间",
          bad_rev.status_code == 422 and bad_rev.json()["error"]["code"] == "MASK_INTERVAL_REVERSED",
          bad_rev.text[:200])
    bad_range = client.post("/api/v1/masks/validate", json={"n_frames": 20, "intervals": [[0, 20]]})
    check("HTTP 掩码校验端点拒绝越界区间",
          bad_range.status_code == 422 and bad_range.json()["error"]["code"] == "MASK_FRAME_OUT_OF_RANGE",
          bad_range.text[:200])

    # Reference frames insufficient: only the bad boundary segment -> index unchanged.
    badref = generate_bundle(scenario="custom_boundary", n_frames=30,
                             intervals=[[0, 2]], seed=DEFAULT_SEED)
    before_badref = INDEX_PATH.read_bytes()
    badref_report = run_inspection(badref["dataset_id"], params=params, store=store)
    check("边界缺帧段参考帧不足返回 REF_FRAMES_INSUFFICIENT",
          badref_report["status"] == "failed"
          and len(badref_report["failures"]) == 1
          and badref_report["failures"][0]["error"]["code"] == "REF_FRAMES_INSUFFICIENT",
          json.dumps(badref_report["failures"], ensure_ascii=False)[:400])
    check("参考帧不足拒绝后已保存索引保持不变",
          INDEX_PATH.read_bytes() == before_badref)
    check("参考帧不足的段未写入索引",
          store.all_records(dataset_id=badref["dataset_id"]) == [])

    # Mixed batch: one bad segment + one good segment -> good record persists,
    # other completed records are not rolled back.
    mixed = generate_bundle(scenario="custom_mixed", n_frames=30,
                            intervals=[[0, 2], [12, 13]], seed=DEFAULT_SEED)
    index_ids_before = set(store.load()["segments"].keys())
    mixed_report = run_inspection(mixed["dataset_id"], params=params, store=store)
    mixed_records = store.all_records(dataset_id=mixed["dataset_id"])
    check("混合批次：坏段被拒、好段完成（partial）",
          mixed_report["status"] == "partial"
          and [f["error"]["code"] for f in mixed_report["failures"]] == ["REF_FRAMES_INSUFFICIENT"]
          and len(mixed_report["completed"]) == 1
          and mixed_report["completed"][0]["start_frame"] == 12,
          json.dumps({"c": mixed_report["completed"], "f": mixed_report["failures"]}, ensure_ascii=False)[:500])
    index_ids_after = set(store.load()["segments"].keys())
    mixed_good_sid = mixed_report["completed"][0]["segment_id"] if mixed_report["completed"] else None
    check("已完成的其他补全段记录保留（无回滚）",
          mixed_good_sid in index_ids_after and index_ids_before <= index_ids_after
          and short_rec["segment_id"] in index_ids_after,
          f"before={len(index_ids_before)} after={len(index_ids_after)} mixed={mixed_good_sid}")
    check("混合批次中仅好段写入索引",
          [r["original_interval"]["start_frame"] for r in mixed_records] == [12])

    # Long branch params missing.
    long_missing = generate_bundle(scenario="custom_long_param", n_frames=30,
                                   intervals=[[10, 17]], seed=DEFAULT_SEED)
    missing_params = CompletionParams(seed=DEFAULT_SEED, long_step=None).validate()
    before_longmiss = INDEX_PATH.read_bytes()
    longmiss_report = run_inspection(long_missing["dataset_id"], params=missing_params, store=store)
    check("长缺帧分支参数缺失返回 LONG_BRANCH_PARAMS_MISSING",
          longmiss_report["status"] == "failed"
          and longmiss_report["failures"][0]["error"]["code"] == "LONG_BRANCH_PARAMS_MISSING",
          json.dumps(longmiss_report["failures"], ensure_ascii=False)[:400])
    check("长分支参数缺失拒绝后索引保持不变",
          INDEX_PATH.read_bytes() == before_longmiss
          and store.all_records(dataset_id=long_missing["dataset_id"]) == [])

    try:
        CompletionParams(w_appearance=0.0, w_motion=0.0).validate()
        check("权重全零参数被 PARAM_INVALID 拒绝", False)
    except BusinessError as exc:
        check("权重全零参数被 PARAM_INVALID 拒绝", exc.code == "PARAM_INVALID", exc.code)

    # ------------------------------------------------------------------ #
    # Report
    # ------------------------------------------------------------------ #
    passed = sum(1 for c in CHECKS if c["status"] == "PASS")
    report = {
        "total": len(CHECKS),
        "passed": passed,
        "failed": len(FAILURES),
        "checks": CHECKS,
        "failures": FAILURES,
        "index_path": str(INDEX_PATH),
        "indexed_segments": len(store.load()["segments"]),
    }
    report_path = ROOT / "data" / "acceptance_report.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print("\n" + "=" * 78)
    print(f"ACCEPTANCE: {passed}/{len(CHECKS)} checks passed; "
          f"indexed segments={report['indexed_segments']}")
    print(f"Report written to {report_path}")
    if FAILURES:
        print("FAILURES:")
        for item in FAILURES:
            print(" -", item)
        return 1
    print("ACCEPTANCE PASSED")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        sys.exit(2)
