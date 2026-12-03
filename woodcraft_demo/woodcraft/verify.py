"""验收自检：对照生成器真值核对偏差/覆盖，并验证错误码、情景判定与确定性。"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import numpy as np

from .calibration import calibrate_tool, calibrate_workpiece
from .config import DEFAULT_SEED
from .generator import generate_sample
from .metadata import load_index_csv
from .parser import parse_text_file
from .pipeline import run_pipeline
from .scenarios import (
    EXPECTED_PARSE_ISSUES,
    build_meta_gap_fixture,
    build_parse_fixtures,
    run_custom_plan,
)
from .storage import Storage
from .trajectories import build_all_trajectories


def _sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _hash_tree(directory: str) -> dict[str, str]:
    root = Path(directory)
    result: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            result[path.relative_to(root).as_posix()] = _sha256_file(str(path))
    return result


def _read_csv_rows(path: str) -> list[dict[str, str]]:
    with open(path, "r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def run_acceptance(workspace_dir: str) -> dict[str, Any]:
    root = Path(workspace_dir)
    root.mkdir(parents=True, exist_ok=True)
    checks: list[dict[str, Any]] = []

    def check(name: str, ok: bool, detail: str = "") -> bool:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})
        flag = "PASS" if ok else "FAIL"
        print(f"[{flag}] {name}" + (f" -- {detail}" if detail and not ok else ""))
        return bool(ok)

    # 1) 生成器确定性与种子差异 -------------------------------------------
    sample_a = root / "sample_seed_20261204"
    sample_a_rerun = root / "sample_seed_20261204_rerun"
    sample_b = root / "sample_seed_20261205"
    truth_a = generate_sample(DEFAULT_SEED, str(sample_a))
    generate_sample(DEFAULT_SEED, str(sample_a_rerun))
    truth_b = generate_sample(DEFAULT_SEED + 1, str(sample_b))
    hash_a = _hash_tree(str(sample_a))
    hash_a2 = _hash_tree(str(sample_a_rerun))
    check("生成器同种子落盘逐文件字节一致", hash_a == hash_a2,
          f"only in first: {set(hash_a) - set(hash_a2)}; differs: "
          f"{[k for k in hash_a if hash_a.get(k) != hash_a2.get(k)]}")
    hash_b = _hash_tree(str(sample_b))
    text_differs = (sample_a / "process.txt").read_text(encoding="utf-8") != \
                   (sample_b / "process.txt").read_text(encoding="utf-8")
    wp_differs = hash_a.get("workpiece.png") != hash_b.get("workpiece.png")
    check("不同种子样本实际不同（文本与工件 PNG）", text_differs and wp_differs,
          f"text_differs={text_differs}, png_differs={wp_differs}")
    check("样本工序数在 4..7 之间", 4 <= len(truth_a["steps"]) <= 7, f"n={len(truth_a['steps'])}")

    # 2) 解析器对照真值 ----------------------------------------------------
    parsed = parse_text_file(str(sample_a / "process.txt"))
    check("工序文本解析无 E_STEP_PARSE 问题", parsed.ok, json.dumps(parsed.issues, ensure_ascii=False))
    check("解析步骤数与真值一致", len(parsed.steps) == len(truth_a["steps"]))
    parse_mismatch = []
    for ps, ts in zip(parsed.steps, truth_a["steps"]):
        if ps.tool_id != ts["tool_id"]:
            parse_mismatch.append(f"step{ps.step_no} tool {ps.tool_id}!={ts['tool_id']}")
        if ps.cycles != ts["cycles"]:
            parse_mismatch.append(f"step{ps.step_no} cycles")
        if abs(ps.stroke_mm - ts["stroke_mm"]) > 1e-6:
            parse_mismatch.append(f"step{ps.step_no} stroke")
        if ps.expected_frames != ts["expected_frames"]:
            parse_mismatch.append(f"step{ps.step_no} frames {ps.expected_frames}!={ts['expected_frames']}")
        if not np.allclose(ps.direction_w, ts["direction_w"], atol=2e-3):
            parse_mismatch.append(f"step{ps.step_no} direction")
        if ps.anchor is None or not np.allclose(ps.anchor, ts["anchor"], atol=0.011):
            parse_mismatch.append(f"step{ps.step_no} anchor {ps.anchor} vs {ts['anchor']}")
    check("解析字段（工具/方向/循环/行程/期望帧/锚点）与真值一致", not parse_mismatch,
          "; ".join(parse_mismatch))
    check("期望帧总数与真值 total_frames 一致",
          sum(s.expected_frames for s in parsed.steps) == truth_a["total_frames"],
          f"{sum(s.expected_frames for s in parsed.steps)} vs {truth_a['total_frames']}")

    # 3) 轮廓标定对照真值 --------------------------------------------------
    plane = calibrate_workpiece(str(sample_a / "workpiece.png"), parsed.workpiece)
    corner_errs = []
    for got, true in zip(plane.quad_px, truth_a["workpiece"]["quad_px"]):
        corner_errs.append(float(np.hypot(got[0] - true[0], got[1] - true[1])))
    check("工件平面四边形标定误差 ≤ 5px", max(corner_errs) <= 5.0,
          f"max={max(corner_errs):.2f} errs={[round(e, 2) for e in corner_errs]}")
    tool_errs = []
    for tool_id, tt in truth_a["tools"].items():
        cal = calibrate_tool(str(sample_a / tt["image"]), tool_id)
        te = tt["endpoint_px"]
        tool_errs.append(float(np.hypot(cal["endpoint_px"][0] - te[0], cal["endpoint_px"][1] - te[1])))
    check("工具端点标定误差 ≤ 3px", max(tool_errs) <= 3.0,
          f"max={max(tool_errs):.2f} errs={[round(e, 2) for e in tool_errs]}")

    # 4) 主流水线（规范样本） ---------------------------------------------
    run_canonical = root / "run_canonical"
    db_canonical = root / "woodcraft_acceptance.db"
    res = run_pipeline(
        sample_dir=str(sample_a), seed=DEFAULT_SEED, out_dir=str(run_canonical),
        db_path=str(db_canonical), sample_id=f"sample_seed_{DEFAULT_SEED}",
    )
    check("主流水线状态 ok", res["status"] == "ok", res.get("code", ""))
    total_frames = truth_a["total_frames"]
    frame_files = sorted((run_canonical / "frames").glob("frame_*.png"))
    check("生成帧数与期望帧数一致且 PNG 齐全",
          len(frame_files) == total_frames and res["frame_count_rendered"] == total_frames,
          f"files={len(frame_files)} expected={total_frames}")
    index_rows = load_index_csv(res["artifacts"]["frame_index_csv"])
    check("元数据索引行数覆盖全部帧", len(index_rows) == total_frames)
    cov = res["coverage"]
    exp_cov = truth_a["expected_coverage"]
    check("规范样本覆盖清单全部覆盖且顺序一致",
          cov["ok"] and cov["missing_steps"] == exp_cov["missing_steps"]
          and cov["out_of_order_steps"] == exp_cov["out_of_order_steps"]
          and cov["actual_interval_order"] == exp_cov["actual_interval_order"],
          json.dumps({k: cov[k] for k in ("missing_steps", "out_of_order_steps", "actual_interval_order")},
                     ensure_ascii=False))
    check("约束生成下无 E_TRACK_DRIFT 步骤",
          all(not rec["drift"] for rec in res["evaluation"]["per_step"]),
          json.dumps([(r["step_no"], r["max_dev_px"]) for r in res["evaluation"]["per_step"]], ensure_ascii=False))

    with Storage(str(db_canonical)) as storage:
        db_steps = storage.list_steps(f"sample_seed_{DEFAULT_SEED}")
        db_frame_count = storage.count_frames(f"sample_seed_{DEFAULT_SEED}")
        db_complete = True
        db_detail = []
        for step in parsed.steps:
            record = storage.query_step(f"sample_seed_{DEFAULT_SEED}", step.step_no)
            if record is None:
                db_complete = False
                db_detail.append(f"step{step.step_no} missing")
                continue
            traj = record["trajectory"]
            latent = record["latent_summary"]
            if len(traj["keyframes"]) != step.expected_frames:
                db_complete = False
                db_detail.append(f"step{step.step_no} traj len")
            if not latent.get("latent_sha256") or latent.get("seed") != DEFAULT_SEED:
                db_complete = False
                db_detail.append(f"step{step.step_no} latent summary")
            if record["expected_frames"] != step.expected_frames:
                db_complete = False
                db_detail.append(f"step{step.step_no} expected frames")
        check("SQLite 仅含完整步骤（轨迹/平面/潜变量摘要/种子/期望帧）",
              db_complete and len(db_steps) == len(parsed.steps) and db_frame_count == total_frames,
              "; ".join(db_detail) or f"steps={len(db_steps)} frames={db_frame_count}")

    # 5) 以生成器真值核对端点偏差 ------------------------------------------
    curve_rows = _read_csv_rows(res["artifacts"]["deviation_curve_csv"])
    truth_ref_by_frame: dict[int, tuple[float, float]] = {}
    for ts in truth_a["steps"]:
        for local, kf in enumerate(ts["keyframes"]):
            truth_ref_by_frame[ts["frame_start"] + local] = (kf[0], kf[1])
    truth_dev_by_step: dict[int, list[float]] = {ts["step_no"]: [] for ts in truth_a["steps"]}
    curve_argmax_ok = True
    for row in curve_rows:
        f = int(row["frame_index"])
        tx, ty = truth_ref_by_frame[f]
        d = float(np.hypot(float(row["obs_x"]) - tx, float(row["obs_y"]) - ty))
        truth_dev_by_step[int(row["step_no"])].append(d)
    truth_stats = []
    truth_check_ok = True
    for ts in truth_a["steps"]:
        devs = np.asarray(truth_dev_by_step[ts["step_no"]])
        truth_stats.append((ts["step_no"], float(devs.mean()), float(devs.max())))
        if devs.mean() > 6.0 or devs.max() > 12.0:
            truth_check_ok = False
    check("生成帧端点对照生成器真值偏差可控（均值≤6px，最大≤12px）", truth_check_ok,
          "; ".join(f"step{no}: mean={m:.2f} max={mx:.2f}" for no, m, mx in truth_stats))
    for rec in res["evaluation"]["per_step"]:
        rows = [r for r in curve_rows if int(r["step_no"]) == rec["step_no"]]
        peak = max(rows, key=lambda r: float(r["deviation_px"]))
        if int(peak["frame_no"]) != rec["max_frame_no"]:
            curve_argmax_ok = False
    check("偏差曲线峰值帧号与评估报告一致", curve_argmax_ok)

    # 5b) 行程裁剪记录对照真值 ------------------------------------------------
    traj_report = json.load(open(res["artifacts"]["trajectories"], encoding="utf-8"))
    truth_by_no = {step["step_no"]: step for step in truth_a["steps"]}
    clipped = [item for item in traj_report if item["crop_record"]["clipped"]]
    crop_ok = len(clipped) >= 1
    crop_detail = []
    for item in clipped:
        true_step = truth_by_no[item["step_no"]]
        if not true_step["crop_record"]["clipped"]:
            crop_ok = False
            crop_detail.append(f"step{item['step_no']} 流水线裁剪但真值未裁剪")
        elif abs(item["crop_px"] - true_step["crop_px"]) > 8.0:
            crop_ok = False
            crop_detail.append(
                f"step{item['step_no']} crop {item['crop_px']:.1f}px vs truth {true_step['crop_px']:.1f}px"
            )
    check("超平面可见范围的行程被裁剪并记录裁剪量（与真值一致）", crop_ok,
          f"clipped_steps={[item['step_no'] for item in clipped]}; {'; '.join(crop_detail)}")

    # 6) 同种子重跑逐帧 + 元数据 + 潜变量完全一致 ---------------------------
    det_a = root / "det_a"
    det_b = root / "det_b"
    res_det_a = run_pipeline(sample_dir=str(sample_a), seed=DEFAULT_SEED, out_dir=str(det_a))
    res_det_b = run_pipeline(sample_dir=str(sample_a), seed=DEFAULT_SEED, out_dir=str(det_b))
    check("确定性重跑两次均成功", res_det_a["status"] == "ok" and res_det_b["status"] == "ok")
    frames_a = _hash_tree(str(det_a / "frames"))
    frames_b = _hash_tree(str(det_b / "frames"))
    check("同种子重跑逐帧 PNG 哈希完全一致", frames_a == frames_b,
          f"frame files {len(frames_a)} vs {len(frames_b)}")
    csv_a = _read_csv_rows(res_det_a["artifacts"]["frame_index_csv"])
    csv_b = _read_csv_rows(res_det_b["artifacts"]["frame_index_csv"])
    for row in csv_a:
        row["frame_path"] = os.path.basename(row["frame_path"])
    for row in csv_b:
        row["frame_path"] = os.path.basename(row["frame_path"])
    check("同种子重跑逐帧元数据（除绝对路径外）完全一致", csv_a == csv_b)
    latent_equal = True
    latent_detail = []
    for step in parsed.steps:
        za = np.load(det_a / "latents" / f"step_{step.step_no:02d}_latent.npz")
        zb = np.load(det_b / "latents" / f"step_{step.step_no:02d}_latent.npz")
        for key in ("z_seq", "residual", "theta", "condition"):
            if not np.array_equal(za[key], zb[key]):
                latent_equal = False
                latent_detail.append(f"step{step.step_no}:{key}")
    check("同种子重跑潜变量序列（z/残差/姿态/条件）逐值一致", latent_equal, ",".join(latent_detail))
    with Storage(str(det_a / "woodcraft.db")) as da, Storage(str(det_b / "woodcraft.db")) as db:
        db_same = True
        for step in parsed.steps:
            ra = da.query_step(f"sample_seed_{DEFAULT_SEED}", step.step_no)
            rb = db.query_step(f"sample_seed_{DEFAULT_SEED}", step.step_no)
            if ra["latent_summary"]["latent_sha256"] != rb["latent_summary"]["latent_sha256"]:
                db_same = False
            if ra["trajectory"]["keyframes"] != rb["trajectory"]["keyframes"]:
                db_same = False
        check("两次运行 SQLite 轨迹与潜变量摘要一致", db_same)

    # 7) 解析错误夹具：E_STEP_PARSE 行号 + 字段 + 不写库 --------------------
    parse_fixtures = build_parse_fixtures(str(root / "parse_fixtures"))
    parse_fixture_ok = True
    parse_fixture_detail = []
    for fname, expected in EXPECTED_PARSE_ISSUES.items():
        prf = parse_text_file(parse_fixtures[fname])
        got = [(i["line_no"], i["field"], i["code"]) for i in prf.issues]
        exp = [(e["line_no"], e["field"], e["code"]) for e in expected]
        if got != exp:
            parse_fixture_ok = False
            parse_fixture_detail.append(f"{fname}: got {got} exp {exp}")
    check("未知工具/缺循环次数均报 E_STEP_PARSE 且指明行号与字段",
          parse_fixture_ok, "; ".join(parse_fixture_detail))
    bad_db = root / "bad_parse.db"
    bad_out = root / "bad_parse_run"
    res_bad = run_pipeline(
        text_path=parse_fixtures["bad_unknown_tool.txt"],
        workpiece_image=str(sample_a / "workpiece.png"),
        tool_dir=str(sample_a / "tools"),
        out_dir=str(bad_out), db_path=str(bad_db), seed=1,
    )
    check("错误文本流水线返回 parse_error/E_STEP_PARSE",
          res_bad["status"] == "parse_error" and res_bad["code"] == "E_STEP_PARSE")
    check("上游解析失败时不创建 SQLite 数据库（无半成品记录）", not bad_db.exists())

    # 8) 缺一步情景 --------------------------------------------------------
    missing_sample = root / "sample_missing"
    truth_missing = generate_sample(7701, str(missing_sample))
    omitted_no = truth_missing["steps"][len(truth_missing["steps"]) // 2]["step_no"]
    rep_missing = run_custom_plan(
        sample_dir=str(missing_sample), out_dir=str(root / "scenario_missing"),
        seed=7701, drop_steps=[omitted_no], scenario_name="missing_step",
    )
    cov_m = rep_missing["coverage"]
    missing_item = next(i for i in cov_m["items"] if i["step_no"] == omitted_no)
    check("缺一步文本/视频准确指出遗漏步骤编号",
          cov_m["missing_steps"] == [omitted_no] and missing_item["status"] == "missing",
          f"missing={cov_m['missing_steps']} expected={omitted_no}")
    check("缺步情景不产生误报乱序", cov_m["out_of_order_steps"] == [] and cov_m["ok"] is False)

    # 9) 两步互换情景 ------------------------------------------------------
    swapped_sample = root / "sample_swapped"
    truth_swapped = generate_sample(7702, str(swapped_sample), force_core=True)
    swap_step_names = {s["step_no"]: s["tool_name"] for s in truth_swapped["steps"]}
    rep_swap = run_custom_plan(
        sample_dir=str(swapped_sample), out_dir=str(root / "scenario_swapped"),
        seed=7702, block_order=[1, 3, 2, 4], scenario_name="swapped_pair",
    )
    cov_s = rep_swap["coverage"]
    check("两步互换准确判定乱序步骤编号 [2,3]",
          cov_s["out_of_order_steps"] == [2, 3]
          and cov_s["actual_interval_order"] == [1, 3, 2, 4],
          f"out={cov_s['out_of_order_steps']} order={cov_s['actual_interval_order']} "
          f"names={swap_step_names}")
    check("互换情景无遗漏步骤", cov_s["missing_steps"] == [])

    # 10) 漂移注入：E_TRACK_DRIFT 与峰值帧号 ------------------------------
    drift_sample = root / "sample_drift"
    truth_drift = generate_sample(7703, str(drift_sample), force_core=True)
    parsed_drift = parse_text_file(str(drift_sample / "process.txt"))
    plane_drift = calibrate_workpiece(str(drift_sample / "workpiece.png"), parsed_drift.workpiece)
    trajs_drift = build_all_trajectories(parsed_drift.steps, plane_drift)
    target_traj = trajs_drift[2]  # 第 3 步：木工刨
    n_target = target_traj.frame_count
    ramp_positions = np.zeros((n_target, 2))
    for j in range(n_target):
        # 缓慢漂移斜坡 + 末帧强峰值，确保峰值帧号不受定位量化噪声影响
        magnitude = 14.0 * j / max(1, n_target - 1)
        if j == n_target - 1:
            magnitude = 20.0
        ramp_positions[j] = target_traj.keyframes[j] + np.asarray(target_traj.direction_img) * magnitude
    rep_drift = run_custom_plan(
        sample_dir=str(drift_sample), out_dir=str(root / "scenario_drift"),
        seed=7703, overrides={3: ramp_positions}, scenario_name="drift_ramp",
    )
    drift_records = {r["step_no"]: r for r in rep_drift["evaluation"]["per_step"]}
    rec3 = drift_records[3]
    expected_peak_frame_no = parsed_drift.steps[2].frame_end
    check("漂移步骤触发 E_TRACK_DRIFT 且峰值帧号正确",
          rec3["drift"] and rec3["code"] == "E_TRACK_DRIFT"
          and rec3["max_frame_no"] == expected_peak_frame_no
          and rec3["max_dev_px"] > 18.0,
          f"rec3={json.dumps(rec3, ensure_ascii=False)} expected_peak_no={expected_peak_frame_no}")
    other_drift = [no for no, r in drift_records.items() if no != 3 and r.get("drift")]
    check("其余步骤不受漂移注入影响", other_drift == [], f"drifted={other_drift}")

    # 11) 元数据缺口：E_META_GAP 报告帧号 ---------------------------------
    meta_fixture = build_meta_gap_fixture(
        res["artifacts"]["frame_index_csv"], total_frames,
        [s.step_no for s in parsed.steps], str(root / "meta_gap"), bad_frame_index=10,
    )
    gap_frames = meta_fixture["report"]["frame_numbers"]
    check("未归属帧以 E_META_GAP 报告正确帧号（第 11 帧）",
          meta_fixture["report"]["code"] == "E_META_GAP" and 11 in gap_frames,
          f"frames={gap_frames}")

    # 12) CLI 烟测：help / coverage 子命令 / query / replay GIF -----------
    project_dir = Path(__file__).resolve().parent.parent
    help_proc = subprocess.run([sys.executable, "-m", "woodcraft", "--help"],
                              cwd=str(project_dir), capture_output=True, text=True, timeout=120)
    check("CLI `python -m woodcraft --help` 可用", help_proc.returncode == 0, help_proc.stderr[-300:])
    cov_proc = subprocess.run(
        [sys.executable, "-m", "woodcraft", "coverage",
         "--index", str(Path(rep_swap["index_csv"])),
         "--text", str(swapped_sample / "process.txt")],
        cwd=str(project_dir), capture_output=True, text=True, timeout=120,
    )
    cli_cov_ok = False
    cli_cov_detail = cov_proc.stderr[-300:]
    if cov_proc.returncode == 0:
        try:
            cli_cov = json.loads(cov_proc.stdout)
            cli_cov_ok = cli_cov.get("out_of_order_steps") == [2, 3]
            cli_cov_detail = json.dumps(cli_cov.get("out_of_order_steps"))
        except json.JSONDecodeError:
            cli_cov_detail = "stdout 非 JSON: " + cov_proc.stdout[-200:]
    check("CLI coverage 对互换情景输出 [2,3]", cli_cov_ok, cli_cov_detail)
    query_proc = subprocess.run(
        [sys.executable, "-m", "woodcraft", "query", "--db", str(db_canonical),
         "--sample-id", f"sample_seed_{DEFAULT_SEED}", "--step", "1"],
        cwd=str(project_dir), capture_output=True, text=True, timeout=120,
    )
    query_ok = False
    if query_proc.returncode == 0:
        try:
            q = json.loads(query_proc.stdout)
            query_ok = len(q["trajectory"]["keyframes"]) == parsed.steps[0].expected_frames
        except (json.JSONDecodeError, KeyError):
            query_ok = False
    check("CLI query 可按步骤编号回看轨迹记录", query_ok, query_proc.stderr[-300:])
    replay_gif = root / "replay_step1.gif"
    with Storage(str(db_canonical)) as storage:
        paths = storage.frame_paths_for_step(f"sample_seed_{DEFAULT_SEED}", 1)
    from .renderer import write_replay_gif
    write_replay_gif(paths, str(replay_gif))
    check("按步重放生成 GIF 帧区间", replay_gif.exists() and replay_gif.stat().st_size > 1000,
          f"size={replay_gif.stat().st_size if replay_gif.exists() else 0} frames={len(paths)}")

    report = {
        "total": len(checks),
        "passed": sum(1 for c in checks if c["ok"]),
        "all_ok": all(c["ok"] for c in checks),
        "checks": checks,
    }
    _write_acceptance_report(root / "acceptance_report.json", report)
    print(f"\n验收自检：{report['passed']}/{report['total']} 通过")
    return report


def _write_acceptance_report(path: Path, report: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
