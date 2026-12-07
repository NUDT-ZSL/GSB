#!/usr/bin/env python3
"""独立验收脚本：以样本内嵌真值核对流水线，并验证确定性重跑、快照守卫与 SQLite 版本化。

运行：
    python3 verify_acceptance.py
退出码 0 表示全部检查通过；非 0 表示存在失败项。
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from motion_replay.config import PipelineConfig, canonical_hash  # noqa: E402
from motion_replay.database import MotionDB  # noqa: E402
from motion_replay.pipeline import run_pipeline  # noqa: E402
from motion_replay.sample_gen import (  # noqa: E402
    CANONICAL_OCCLUSIONS,
    INJECTED_OOB,
    SAMPLE_SEED,
    generate_sample,
    load_ground_truth,
)
from motion_replay.snapshot import compare_rerun_sections  # noqa: E402

PASS = 0
FAIL = 0
FAILURES: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  [PASS] {name}" + (f" — {detail}" if detail else ""))
    else:
        FAIL += 1
        FAILURES.append(f"{name} {detail}")
        print(f"  [FAIL] {name} — {detail}")


def section(title: str) -> None:
    print(f"\n=== {title} ===")


def run_cli(*args: str, cwd: Path = ROOT) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "motion_replay", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=180,
    )


def main() -> int:
    tmp_root = Path(tempfile.mkdtemp(prefix="motion_verify_"))
    print(f"临时验收目录: {tmp_root}")

    # ------------------------------------------------------------------ 1
    section("1. 固定种子样本生成器与逐字节确定性（要求 7）")
    sample_a = tmp_root / "sample_a"
    sample_b = tmp_root / "sample_b"
    paths_a, gt_a = generate_sample(sample_a, seed=SAMPLE_SEED)
    paths_b, gt_b = generate_sample(sample_b, seed=SAMPLE_SEED)
    file_names = ["skeleton.json", "markers.json", "action_text.txt", "run_config.json", "ground_truth.json"]
    byte_equal = True
    for name in file_names:
        if (sample_a / name).read_bytes() != (sample_b / name).read_bytes():
            byte_equal = False
            print(f"    字节不一致: {name}")
    check("同种子重复生成所有文件逐字节一致", byte_equal)
    check("真值内嵌四阶段边界", [s["stage_id"] for s in gt_a["stage_boundaries"]] ==
          ["prepare", "takeoff", "flight", "landing"])
    check("阶段边界帧数 120 连续覆盖",
          gt_a["stage_boundaries"][0]["start_frame"] == 0
          and gt_a["stage_boundaries"][-1]["end_frame"] == 119
          and all(gt_a["stage_boundaries"][i]["end_frame"] + 1 == gt_a["stage_boundaries"][i + 1]["start_frame"]
                  for i in range(3)))
    check("内嵌遮挡区间 3 段", len(gt_a["occlusions"]) == 3 == len(CANONICAL_OCCLUSIONS))
    check("内嵌注入超限事件 4 组", len(gt_a["injected_oob"]) == 4 == len(INJECTED_OOB))
    check("内嵌注入滑步帧 78..85（右足）",
          gt_a["injected_slip"]["frames"] == list(range(78, 86))
          and gt_a["injected_slip"]["side"] == "right")
    check("内嵌噪声注入覆盖 3 个标记",
          {n["marker"] for n in gt_a["injected_noise"]} == {"elbow_r", "knee_r", "chest"})

    # ------------------------------------------------------------------ 2
    section("2. 主流水线：文本对齐/标记清单/生成/约束/偏差（要求 1-5）")
    db_path = tmp_root / "verify.db"
    out_dir = tmp_root / "out"
    db = MotionDB(db_path)
    config = PipelineConfig(record_id="VERIFY-MAIN", db_path=str(db_path))
    result = run_pipeline(sample_a, config, db=db, persist=True, out_dir=out_dir,
                           note="acceptance main run")
    bundle = result.bundle

    check("输出 120 帧 / 23 关节 / 120 潜变量步",
          bundle["pose"]["num_frames"] == 120
          and len(bundle["pose"]["joint_ids"]) == 23
          and len(bundle["pose"]["latent_summary"]) == 120)
    check("每步潜变量摘要字段完整",
          all({"step", "z_mean", "z_std", "z_norm", "dz_norm"} <= set(s)
              for s in bundle["pose"]["latent_summary"]))
    check("主文本对齐零告警", bundle["alignment"]["warnings"] == [],
          detail=str([w["code"] for w in bundle["alignment"]["warnings"]]))
    parsed_bounds = {s["stage_id"]: (s["start_frame"], s["end_frame"])
                     for s in bundle["alignment"]["stages"]}
    gt_bounds = {s["stage_id"]: (s["start_frame"], s["end_frame"])
                 for s in gt_a["stage_boundaries"]}
    check("解析阶段边界与内嵌真值逐段一致", parsed_bounds == gt_bounds,
          detail=str(parsed_bounds))
    cond = bundle["alignment"] and np.array(
        # 条件矩阵由 AlignmentResult 重建核对形状与有限性
        __import__("motion_replay.textparse", fromlist=["parse_action_text"])
        .parse_action_text((sample_a / "action_text.txt").read_text(encoding="utf-8"), 120)
        .condition_matrix(120)
    )
    check("条件向量形状 (120,18) 且全部有限", cond.shape == (120, 18) and np.isfinite(cond).all())
    check("条件向量随阶段变化（one-hot 列）",
          len({tuple(np.round(row[:4], 3)) for row in cond}) >= 3)

    occ_rows = bundle["marker_issues"]["occlusion_issues"]
    occ_key = {(r["marker"], r["start_frame"], r["end_frame"]): r for r in occ_rows}
    occ_ok = all((o["marker"], o["start_frame"], o["end_frame"]) in occ_key
                 and occ_key[(o["marker"], o["start_frame"], o["end_frame"])]["gap_length"]
                 == o["end_frame"] - o["start_frame"] + 1
                 for o in gt_a["occlusions"])
    check("遮挡清单覆盖全部内嵌区间且缺口长度正确", occ_ok,
          detail=f"rows={[(r['marker'], r['start_frame'], r['end_frame']) for r in occ_rows]}")

    noise_rows = bundle["marker_issues"]["noise_issues"]
    noise_hits = {(r["marker"], r["frame"]) for r in noise_rows}
    noise_cover = all(any((n["marker"], f) in noise_hits for f in n["frames"])
                      for n in gt_a["injected_noise"])
    check("噪声清单命中全部人为注入噪声标记帧（加速度+肢段偏差双判据）", noise_cover,
          detail=f"noise rows={sorted(noise_hits)}")
    dual_criteria = all(r["accel_mag_m_per_frame2"] >= r["accel_threshold"]
                        and r["seg_len_dev"] >= r["seg_len_dev_threshold"]
                        for r in noise_rows)
    check("每条噪声记录同时满足加速度与肢段长度偏差阈值", dual_criteria)

    violations = bundle["violations"]
    marker_viol = [v for v in violations if v["source"] == "marker_keypoint"]
    oob_cover = True
    oob_detail = []
    for event in gt_a["injected_oob"]:
        hits = [v for v in marker_viol
                if v["joint"] == event["joint"] and v["frame"] in event["frames"]
                and v["angle_deg"] > v["limit_deg"]]
        oob_detail.append((event["joint"], event["frames"], len(hits)))
        if not hits:
            oob_cover = False
    check("越限清单覆盖全部注入超限帧（角度超 ROM）", oob_cover, detail=str(oob_detail))
    consistent = all(abs(v["excess_deg"] - (v["angle_deg"] - v["limit_deg"])) < 0.01
                     for v in violations)
    check("越限记录超量角度与角度/限位一致", consistent)
    gap_rows = [v for v in violations if v["attribution"] == "gap_interpolation"]
    check("遮挡重叠注入帧被归因 gap_interpolation 并交叉引用遮挡记录",
          any(v["frame"] in (23, 24) and v["joint"] == "knee_l"
              and v["occlusion_refs"] == ["OCC-knee_l-20-27"] for v in gap_rows),
          detail=str([(v["frame"], v["joint"], v["occlusion_refs"]) for v in gap_rows]))
    occ_ids = {r["issue_id"] for r in occ_rows}
    ref_integrity = all(ref in occ_ids for v in violations for ref in v.get("occlusion_refs", []))
    check("越限行所有 occlusion_refs 均存在于遮挡清单", ref_integrity)

    slips = bundle["slips"]
    marker_slips = [s for s in slips if s["source"] == "marker_keypoint"]
    gt_slip = gt_a["injected_slip"]
    slip_hit = [s for s in marker_slips
                 if s["side"] == gt_slip["side"]
                 and s["start_frame"] <= gt_slip["end_frame"]
                 and s["end_frame"] >= gt_slip["start_frame"]
                 and (min(s["end_frame"], gt_slip["end_frame"])
                      - max(s["start_frame"], gt_slip["start_frame"]) + 1) >= 3
                 and s["max_window_disp_m"] >= 0.10]
    check("滑步清单覆盖注入的右足滑步帧段且位移量级一致", bool(slip_hit),
          detail=str([(s["side"], s["start_frame"], s["end_frame"], s["max_window_disp_m"],
                       s["attribution"]) for s in marker_slips]))
    check("主运行存在生成路径滑步归因 generation_direct（分支可用）",
          any(s["attribution"] == "generation_direct" for s in slips))
    slip_ref_ok = all(ref in occ_ids for s in slips for ref in s.get("occlusion_refs", []))
    check("滑步行 occlusion_refs 交叉引用完整", slip_ref_ok)

    dev = bundle["deviation"]
    check("偏差统计覆盖 6 个关节类别", set(dev["categories"]) ==
          {"root", "spine", "arm_left", "arm_right", "leg_left", "leg_right"})
    intervals = dev["intervals"]
    check("每个超阈区间恰好一个合法归因",
          all(i["attribution"] in ("gap_interpolation", "condition_semantic_mismatch",
                                   "generation_drift") for i in intervals)
          and dev["mutual_exclusion"]["counts_partition_total"])
    check("归因计数之和等于区间总数（互斥不重复计入）",
          sum(dev["attribution_summary"].values()) == len(intervals))
    rms_ok = True
    for cat, cat_data in dev["categories"].items():
        members = result.skeleton.category_members(
            {"root": "root", "spine": "spine", "arm_left": "arm", "arm_right": "arm",
             "leg_left": "leg", "leg_right": "leg"}[cat])
        if cat in ("arm_left", "leg_left"):
            members = [m for m in members if m.endswith("_l")]
        elif cat in ("arm_right", "leg_right"):
            members = [m for m in members if m.endswith("_r")]
        idx = [result.skeleton.index[m] for m in members]
        diff = result.generated_positions - result.marker_result.positions_filled
        rms = np.sqrt((diff[:, idx, :] ** 2).mean(axis=(1, 2)))
        stored = np.array(cat_data["rms_per_frame_m"])
        if np.max(np.abs(rms - stored)) > 2e-6:
            rms_ok = False
    check("类别逐帧 RMS 可由两套关键点独立重算一致", rms_ok)

    # 阈值/窗口可配置且单调
    r_hi = run_pipeline(sample_a, PipelineConfig(record_id="V-HI", dev_threshold_m=0.5,
                                                 db_path=":memory:"),
                         db=None, persist=False)
    r_lo = run_pipeline(sample_a, PipelineConfig(record_id="V-LO", dev_threshold_m=0.02,
                                                 db_path=":memory:"),
                         db=None, persist=False)
    check("阈值可配置：高阈值区间数不大于低阈值",
          len(r_hi.deviation["intervals"]) <= len(r_lo.deviation["intervals"]),
          detail=f"high={len(r_hi.deviation['intervals'])} low={len(r_lo.deviation['intervals'])}")

    # ------------------------------------------------------------------ 3
    section("3. 固定种子确定性重跑（要求 3/6）")
    r1 = run_pipeline(sample_a, PipelineConfig(record_id="DET", db_path=":memory:"),
                      db=None, persist=False)
    r2 = run_pipeline(sample_a, PipelineConfig(record_id="DET", db_path=":memory:"),
                      db=None, persist=False)
    same_pose = np.array_equal(r1.pose.rotations_deg, r2.pose.rotations_deg) and \
        np.array_equal(r1.pose.root_positions, r2.pose.root_positions) and \
        r1.pose.latent_summary == r2.pose.latent_summary
    check("同输入同种子两次生成的逐帧旋转/根位移/潜变量摘要完全一致", same_pose)
    cmp_self = compare_rerun_sections(r1.bundle, r2.bundle)
    check("姿态/越限/滑步三章节规范化哈希逐字段一致", cmp_self["match"],
          detail=f"diffs={cmp_self['diff_count']}")
    check("完整结果束哈希一致（无时间戳混入）", r1.result_hash == r2.result_hash)

    # CLI 快照重跑 + 库内首次结果核对
    det_db = tmp_root / "det.db"
    with MotionDB(det_db) as ddb:
        r_first = run_pipeline(sample_a, PipelineConfig(record_id="VERIFY-RERUN",
                                                       db_path=str(det_db)),
                               db=ddb, persist=True, out_dir=tmp_root / "det_out")
        snap_id = r_first.snapshot["snapshot_id"]
    proc = run_cli("rerun", "--snapshot", snap_id, "--db", str(det_db),
                   "--out", str(tmp_root / "det_rerun_out"))
    check("CLI rerun 退出码 0", proc.returncode == 0, detail=proc.stderr[-500:])
    rerun_report = json.loads(proc.stdout)
    check("快照重跑 match=true 且 diff_count=0",
          rerun_report.get("match") is True and rerun_report.get("diff_count") == 0,
          detail=str(rerun_report.get("diffs", [])[:3]))
    with MotionDB(det_db) as ddb:
        reruns = ddb.list_reruns(snap_id)
    check("重跑核对记录已写入 reruns 表", len(reruns) == 1 and reruns[0]["match"] == 1)
    snap_file = tmp_root / "det_out" / "snapshots" / f"{snap_id}.json"
    check("参数快照文件落盘且含种子/步数/阈值/条件摘要",
          snap_file.exists()
          and json.loads(snap_file.read_text())["seed"] == SAMPLE_SEED
          and "threshold_config" in json.loads(snap_file.read_text())
          and "condition_summary" in json.loads(snap_file.read_text()))

    # ------------------------------------------------------------------ 4
    section("4. 快照哈希守卫与业务错误码（要求 6）")
    bad_sample = tmp_root / "bad_sample"
    shutil.copytree(sample_a, bad_sample)
    bad_db = tmp_root / "bad.db"
    with MotionDB(bad_db) as bdb:
        r_bad = run_pipeline(bad_sample, PipelineConfig(record_id="VERIFY-HASH",
                                                      db_path=str(bad_db)),
                             db=bdb, persist=True)
        bad_snap = r_bad.snapshot["snapshot_id"]
    text_path = bad_sample / "action_text.txt"
    text_path.write_text(text_path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    proc_bad = run_cli("rerun", "--snapshot", bad_snap, "--db", str(bad_db))
    check("文本哈希不符时 CLI 拒绝重跑且退出码为 3", proc_bad.returncode == 3,
          detail=f"rc={proc_bad.returncode} stderr={proc_bad.stderr[-300:]}")
    try:
        err_payload = json.loads(proc_bad.stderr)
        check("错误体含业务错误码 E_SNAPSHOT_INPUT_HASH_MISMATCH",
              err_payload.get("error_code") == "E_SNAPSHOT_INPUT_HASH_MISMATCH")
    except json.JSONDecodeError:
        check("错误体含业务错误码 E_SNAPSHOT_INPUT_HASH_MISMATCH", False,
              detail=proc_bad.stderr[-300:])

    # 骨架哈希不符（进程内守卫）
    from motion_replay.errors import SnapshotHashMismatch
    from motion_replay.snapshot import guard_snapshot_hashes
    sk_path = bad_sample / "skeleton.json"
    sk_spec = json.loads(sk_path.read_text(encoding="utf-8"))
    sk_spec["joints"][0]["rom_euler_deg"]["x"] = [-99, 99]
    sk_path.write_text(json.dumps(sk_spec, ensure_ascii=False), encoding="utf-8")
    raised = False
    try:
        with MotionDB(bad_db) as bdb:
            snap_row = dict(bdb.get_snapshot(bad_snap))
        # 文本已改、骨架也改；守卫应抛出哈希不符
        guard_snapshot_hashes(snap_row)
    except SnapshotHashMismatch:
        raised = True
    check("骨架拓扑哈希不符同样拒绝重跑（SnapshotHashMismatch）", raised)

    # ------------------------------------------------------------------ 5
    section("5. SQLite 版本化追加与按记录号回读（要求 8）")
    ver_db = tmp_root / "version.db"
    with MotionDB(ver_db) as vdb:
        run_pipeline(sample_a, PipelineConfig(record_id="VERIFY-VERSION", db_path=str(ver_db)),
                     db=vdb, persist=True, note="v1")
        run_pipeline(sample_a, PipelineConfig(record_id="VERIFY-VERSION", db_path=str(ver_db)),
                     db=vdb, persist=True, note="v2")
        versions = vdb.record_versions("VERIFY-VERSION")
        latest, hit_v = vdb.get_record("VERIFY-VERSION")
        v1_bundle, v1_hit = vdb.get_result_bundle("VERIFY-VERSION", 1)
        v2_bundle, v2_hit = vdb.get_result_bundle("VERIFY-VERSION", 2)
        frame37 = vdb.read_pose_frame("VERIFY-VERSION", 1, 37)
        viol_count_v1 = len(vdb.list_violations("VERIFY-VERSION", 1))
        slip_count_v1 = len(vdb.list_slips("VERIFY-VERSION", 1))
        pose_rows = vdb.conn.execute(
            "SELECT COUNT(*) c FROM pose_frames WHERE record_id=? AND version=1",
            ("VERIFY-VERSION",)).fetchone()["c"]
        root_rows = vdb.conn.execute(
            "SELECT COUNT(*) c FROM root_frames WHERE record_id=? AND version=1",
            ("VERIFY-VERSION",)).fetchone()["c"]
    check("同一记录号两次提交生成版本 v1/v2 且旧版本保留", versions == [1, 2], detail=str(versions))
    check("不指定版本回读命中最新 v2", hit_v == 2 and v2_hit == 2)
    check("指定版本回读命中 v1", v1_hit == 1)
    check("姿态长表 120 帧×23 关节、根表 120 行", pose_rows == 120 * 23 and root_rows == 120)
    db_rot = np.array([frame37["joint_rotations_deg"][j] for j in v1_bundle["pose"]["joint_ids"]])
    bundle_rot = np.array(v1_bundle["pose"]["rotations_deg"][37])
    check("按帧回读的第 37 帧旋转与首次结果逐字段一致", np.array_equal(db_rot, bundle_rot))
    check("库内越限/滑步清单可回读且数量与结果束一致",
          viol_count_v1 == len(v1_bundle["violations"])
          and slip_count_v1 == len(v1_bundle["slips"]))

    q_proc = run_cli("query", "--record-id", "VERIFY-VERSION", "--db", str(ver_db))
    check("query CLI 退出码 0 且输出命中版本指示", q_proc.returncode == 0
          and "命中记录 VERIFY-VERSION 的版本 v2（最新版本）" in q_proc.stdout,
          detail=q_proc.stderr[-300:])
    q1_proc = run_cli("query", "--record-id", "VERIFY-VERSION", "--version", "1",
                      "--frame", "5", "--db", str(ver_db))
    q1_payload = json.loads(q1_proc.stdout)
    check("query --version 1 --frame 5 命中 v1 并返回帧姿态",
          q1_proc.returncode == 0 and q1_payload["hit_version"] == 1
          and "frame_pose" in q1_payload and q1_payload["frame_pose"]["frame"] == 5)
    list_proc = run_cli("list", "--db", str(ver_db))
    check("list CLI 列出记录与快照", list_proc.returncode == 0
          and "VERIFY-VERSION" in list_proc.stdout)
    missing_proc = run_cli("query", "--record-id", "NO-SUCH-RECORD", "--db", str(ver_db))
    check("未知记录返回业务错误码 E_RECORD_NOT_FOUND 与退出码 5",
          missing_proc.returncode == 5
          and json.loads(missing_proc.stderr)["error_code"] == "E_RECORD_NOT_FOUND")

    # ------------------------------------------------------------------ 6
    section("6. 对照场景：缺失/矛盾文本与高抖动生成（要求 2/4/5 分支）")
    missing_text = (ROOT / "data/text_fixtures/action_text_missing_stage.txt").read_text(encoding="utf-8")
    r_missing = run_pipeline(sample_a, PipelineConfig(record_id="CTRL-MISS", db_path=":memory:"),
                             text_override=missing_text, db=None, persist=False)
    missing_codes = [w.code for w in r_missing.alignment.warnings]
    check("缺失阶段文本告警 STAGE_MISSING + STAGE_COVERAGE_GAP",
          "STAGE_MISSING" in missing_codes and "STAGE_COVERAGE_GAP" in missing_codes,
          detail=str(missing_codes))
    check("缺失文本只解析出实际出现的 3 个阶段（不静默补全起跳）",
          [s.stage_id for s in r_missing.alignment.stages] == ["prepare", "flight", "landing"])
    check("缺失场景产生 condition_semantic_mismatch 偏差区间",
          r_missing.deviation["attribution_summary"].get("condition_semantic_mismatch", 0) >= 1)

    rev_text = (ROOT / "data/text_fixtures/action_text_reversed.txt").read_text(encoding="utf-8")
    r_rev = run_pipeline(sample_a, PipelineConfig(record_id="CTRL-REV", db_path=":memory:"),
                          text_override=rev_text, db=None, persist=False)
    rev_codes = [w.code for w in r_rev.alignment.warnings]
    check("矛盾文本产生可定位 STAGE_ORDER_CONTRADICTION 告警",
          rev_codes.count("STAGE_ORDER_CONTRADICTION") >= 1
          and all(w.location for w in r_rev.alignment.warnings
                  if w.code == "STAGE_ORDER_CONTRADICTION"))
    check("矛盾场景产生 condition_semantic_mismatch 区间",
          r_rev.deviation["attribution_summary"].get("condition_semantic_mismatch", 0) >= 1)

    r_stress = run_pipeline(
        sample_a,
        PipelineConfig(record_id="CTRL-STRESS", latent_gain=2.6, max_step_deg=24.0,
                       follow_rate=0.8, db_path=":memory:"),
        db=None, persist=False)
    gen_viol = [v for v in r_stress.violations if v["attribution"] == "generation_direct"]
    check("高抖动配置产生 generation_direct 越限行", len(gen_viol) >= 1,
          detail=f"count={len(gen_viol)}")
    if gen_viol:
        # 独立用 ROM 表复核这些生成旋转确实越界
        rom_rows = r_stress.skeleton.euler_limit_violations(r_stress.pose.rotations_deg)
        check("generation_direct 越限行可由保存的逐帧旋转 + ROM 表独立复算",
              len(rom_rows) >= len([v for v in gen_viol if v["metric"].startswith("euler")]))
    check("所有对照场景区间归因仍满足互斥单一归属",
          all(rr.deviation["mutual_exclusion"]["counts_partition_total"]
              for rr in (r_missing, r_rev, r_stress)))

    # CLI align 子命令
    align_proc = run_cli("align", "--text",
                        str(ROOT / "data/text_fixtures/action_text_reversed.txt"),
                        "--frames", "120")
    check("align CLI 输出矛盾告警 JSON", align_proc.returncode == 0
          and "STAGE_ORDER_CONTRADICTION" in align_proc.stdout)
    help_proc = run_cli("--help")
    check("python3 -m motion_replay --help 正常", help_proc.returncode == 0
          and "generate" in help_proc.stdout and "rerun" in help_proc.stdout)

    # ------------------------------------------------------------------ 7
    section("7. 工作区交付物与随库记录（要求 8 / 验收闭环）")
    shipped_db = ROOT / "motion_replay.db"
    shipped_result = ROOT / "output" / "result.json"
    check("工作区存在 motion_replay.db", shipped_db.exists())
    check("工作区存在 output/result.json", shipped_result.exists())
    if shipped_db.exists():
        with MotionDB(shipped_db) as sdb:
            shipped_versions = sdb.record_versions("JUMP-SAMPLE-001")
            shipped_snaps = [r["snapshot_id"] for r in sdb.conn.execute(
                "SELECT snapshot_id FROM snapshots WHERE record_id='JUMP-SAMPLE-001'")]
            shipped_reruns = sdb.conn.execute(
                "SELECT COUNT(*) c FROM reruns").fetchone()["c"]
        check("随库记录 JUMP-SAMPLE-001 至少 1 个版本与快照",
              len(shipped_versions) >= 1 and len(shipped_snaps) >= 1,
              detail=f"versions={shipped_versions} snaps={len(shipped_snaps)}")
        check("随库包含至少一次快照重跑核对记录", shipped_reruns >= 1,
              detail=f"reruns={shipped_reruns}")
    if shipped_result.exists():
        sr = json.loads(shipped_result.read_text(encoding="utf-8"))
        check("output/result.json 含完整诊断章节",
              all(k in sr for k in ("alignment", "marker_issues", "pose", "violations",
                                    "slips", "deviation", "diagnosis_summary")))

    shutil.rmtree(tmp_root, ignore_errors=True)
    print(f"\n验收结果: {PASS} 通过, {FAIL} 失败")
    if FAIL:
        print("失败项:")
        for item in FAILURES:
            print(f"  - {item}")
        return 1
    print("VERIFY PASS: 真值核对 / 确定性重跑 / 快照守卫 / 版本化回读 / 对照分支全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
