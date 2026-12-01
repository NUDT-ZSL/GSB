"""面向固定种子真值的独立验收核算。

验收内容：
1. 生成器确定性：同参数重新生成与已交付数据集逐字节一致；
2. 配准精度：估计位姿 vs 真值位姿（旋转/平移），失败视角必须为 E_POSE 且无位姿；
3. 独立投影：用验收脚本自己的投影代码核算标靶重投影；
4. 偏差核算：用两批真值关键点坐标独立计算偏差与超差标记，与批次记录比对；
5. 区域统计/排序、掩码 IoU 与行人/树木排除、不完整标记；
6. 局部重算与全量逐点一致、越界业务码。
"""
from __future__ import annotations

import hashlib
import json
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image

from .codes import BusinessError
from .generate import generate_dataset
from .imgutil import load_rgb
from .markers import detect_markers
from .model import ArtworkModel
from .pipeline import recompute_batch
from .render import rasterize_part_labels
from .store import RecordStore

ROT_TOL_DEG = 0.8
C_TOL_M = 0.10
DEV_TOL_M = 0.020
TRUTH_REPROJ_TOL_PX = 2.5
MASK_IOU_MIN = 0.65
ACTOR_OVERLAP_MAX_PX = 128


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _indep_project(X: np.ndarray, K: np.ndarray, R: np.ndarray, C: np.ndarray) -> np.ndarray:
    """验收专用独立投影实现（不调用内核投影函数）。"""
    X = np.asarray(X, dtype=np.float64).reshape(-1, 3)
    rel = X - np.asarray(C, dtype=np.float64)[None, :]
    xc = rel @ R.T  # 等价 (R @ (X-C).T).T
    z = xc[:, 2]
    u = K[0, 0] * xc[:, 0] / z + K[0, 2]
    v = K[1, 1] * xc[:, 1] / z + K[1, 2]
    return np.stack([u, v], axis=1)


def _rotation_angle_deg(Ra: np.ndarray, Rb: np.ndarray) -> float:
    return float(np.degrees(np.arccos(np.clip((np.trace(Ra @ Rb.T) - 1) / 2, -1, 1))))


def _hash_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


class _Checks:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self.failures: list[str] = []
        self.metrics: dict = {}

    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        self.lines.append(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" —— {detail}" if detail else ""))
        if not ok:
            self.failures.append(name)
        return ok

    def info(self, msg: str) -> None:
        self.lines.append(f"[INFO] {msg}")


def _compare_tree_bytes(a: Path, b: Path) -> list[str]:
    diffs = []
    files_a = {p.relative_to(a): p for p in a.rglob("*") if p.is_file()}
    files_b = {p.relative_to(b): p for p in b.rglob("*") if p.is_file()}
    if set(files_a) != set(files_b):
        only_a = sorted(str(p) for p in files_a.keys() - files_b.keys())[:5]
        only_b = sorted(str(p) for p in files_b.keys() - files_a.keys())[:5]
        diffs.append(f"文件列表不一致 only_a={only_a} only_b={only_b}")
        return diffs
    for rel in sorted(files_a):
        if _hash_file(files_a[rel]) != _hash_file(files_b[rel]):
            diffs.append(str(rel))
    return diffs


def run_verification(
    current_dir: str | Path,
    baseline_dir: str | Path,
    store_root: str | Path,
    batch_id: str | None = None,
    check_determinism: bool = True,
) -> dict:
    chk = _Checks()
    cur = Path(current_dir)
    base = Path(baseline_dir)
    store = RecordStore(store_root)
    batch_id = batch_id or cur.name

    chk.info(f"当前批次数据集：{cur}；基准数据集：{base}；存储：{store_root}；批次：{batch_id}")

    # ---- 0. 输入与记录 ---------------------------------------------------
    try:
        rec = store.load_batch(batch_id)
        chk.check("批次记录可载入且版本兼容", True, batch_id)
    except BusinessError as exc:
        chk.check("批次记录可载入且版本兼容", False, f"{exc.code} {exc.message}")
        text = "\n".join(chk.lines)
        return {"passed": False, "text": text, "failures": chk.failures, "metrics": {}}

    cur_kp_truth = {k["kp_id"]: k for k in _load_json(cur / "truth" / "keypoints.json")["keypoints"]}
    base_kp_truth = {k["kp_id"]: k for k in _load_json(base / "truth" / "keypoints.json")["keypoints"]}
    cur_gen = _load_json(cur / "truth" / "generator.json")
    model = ArtworkModel.load(cur / "model" / "artwork_model.json")
    cam_meta = _load_json(cur / "camera.json")
    K = np.array(cam_meta["K"], dtype=np.float64)
    W, H = int(cam_meta["width"]), int(cam_meta["height"])

    # ---- 1. 确定性 -------------------------------------------------------
    if check_determinism:
        with tempfile.TemporaryDirectory() as td:
            regen = Path(td) / "regen"
            info = generate_dataset(
                seed=int(cur_gen["seed"]), out_dir=regen, scenario=cur_gen["scenario"],
                n_good_views=sum(1 for v in cur_gen["views"] if v["kind"] == "orbit"),
                with_blocked_view=any(v["kind"] == "blocked" for v in cur_gen["views"]),
                width=int(cur_gen["width"]), height=int(cur_gen["height"]),
                supersample=int(cur_gen["supersample"]),
            )
            diffs = _compare_tree_bytes(cur, regen)
            chk.check("同种子重生成与交付数据集逐字节一致（图像+真值）", not diffs,
                      f"差异文件 {diffs[:5]}" if diffs else f"{info['n_views']} 视图全部一致")

    # ---- 2. 配准精度与失败标记 ------------------------------------------
    truth_poses = {}
    for p in sorted((cur / "truth" / "poses").glob("view_*.json")):
        tp = _load_json(p)
        truth_poses[int(tp["view_index"])] = tp

    pose_metrics = []
    blocked_views = [vi for vi, tp in truth_poses.items() if tp.get("kind") == "blocked"]
    for v in rec["views"]:
        vi = v["view_index"]
        tp = truth_poses.get(vi)
        if v["status"] == "ok":
            assert v["pose"] is not None
            R_est = np.array(v["pose"]["R_wc"], dtype=np.float64)
            C_est = np.array(v["pose"]["C"], dtype=np.float64)
            R_true = np.array(tp["R_wc"], dtype=np.float64)
            C_true = np.array(tp["C_world"], dtype=np.float64)
            rot_err = _rotation_angle_deg(R_est, R_true)
            c_err = float(np.linalg.norm(C_est - C_true))
            pose_metrics.append((vi, rot_err, c_err, v["reprojection_error_px"], v["match_count"]))
            chk.check(
                f"视图 {vi:02d} 位姿精度",
                rot_err < ROT_TOL_DEG and c_err < C_TOL_M,
                f"旋转误差 {rot_err:.4f}°（阈 {ROT_TOL_DEG}），中心误差 {c_err * 1000:.1f}mm（阈 {C_TOL_M * 1000:.0f}），"
                f"重投影 RMS {v['reprojection_error_px']:.3f}px，内点 {v['match_count']}",
            )
        else:
            chk.check(
                f"视图 {vi:02d} 配准失败标记为 E_POSE 且无默认位姿",
                v.get("business_code") == "E_POSE" and v.get("pose") is None and bool(v.get("reason")),
                f"code={v.get('business_code')} reason={v.get('reason')}",
            )
    chk.metrics["pose"] = pose_metrics
    if blocked_views:
        blocked_recs = [v for v in rec["views"] if v["view_index"] in blocked_views]
        chk.check("遮挡视角确实进入 E_POSE 失败列表",
                  all(v["status"] == "failed" and v["business_code"] == "E_POSE" for v in blocked_recs),
                  f"blocked={blocked_views}")

    # ---- 3. 独立投影核算标靶重投影 --------------------------------------
    reproj_residuals = []
    for v in rec["views"]:
        vi = v["view_index"]
        if v["status"] != "ok":
            continue
        tp = truth_poses[vi]
        Kt = np.array(tp["K"], dtype=np.float64)
        Rt = np.array(tp["R_wc"], dtype=np.float64)
        Ct = np.array(tp["C_world"], dtype=np.float64)
        rgb = load_rgb(cur / tp["image"])
        dets = detect_markers(rgb, model)
        for det in dets:
            kt = cur_kp_truth[det.kp_id]
            p_true = np.array(kt["xyz_true"], dtype=np.float64)
            uv_pred = _indep_project(p_true[None, :], Kt, Rt, Ct)[0]
            reproj_residuals.append(float(np.linalg.norm(uv_pred - np.array([det.x, det.y]))))
    if reproj_residuals:
        rms = float(np.sqrt(np.mean(np.square(reproj_residuals))))
        med = float(np.median(reproj_residuals))
        p95 = float(np.percentile(reproj_residuals, 95))
        chk.check("真值位姿+真值关键点对检测标靶的独立重投影（P95/中位）",
                  p95 < TRUTH_REPROJ_TOL_PX and med < 1.2,
                  f"RMS={rms:.3f}px，中位={med:.3f}px，P95={p95:.3f}px，样本 {len(reproj_residuals)}")
        chk.metrics["truth_reproj_rms_px"] = round(rms, 4)
        chk.metrics["truth_reproj_p95_px"] = round(p95, 4)

    # ---- 4. 偏差独立核算与超差标记 --------------------------------------
    kp_recs = {k["kp_id"]: k for k in rec["keypoints"]}
    dev_rows = []
    flag_mismatch = []
    dev_max_err = 0.0
    skipped_quality = []
    for kp_id, kt_cur in cur_kp_truth.items():
        kt_base = base_kp_truth.get(kp_id)
        rec_k = kp_recs.get(kp_id)
        if kt_base is None or rec_k is None:
            flag_mismatch.append(f"{kp_id}: 缺少真值或记录")
            continue
        delta_true = float(np.linalg.norm(
            np.array(kt_cur["xyz_true"]) - np.array(kt_base["xyz_true"])
        ))
        tol = model.zones[kt_cur["zone_id"]].tolerance_m
        true_exceed = delta_true > tol
        if not rec_k.get("judged") or rec_k.get("delta_m") is None:
            skipped_quality.append(f"{kp_id}({rec_k.get('quality')})")
            continue
        delta_rec = float(rec_k["delta_m"])
        err = abs(delta_rec - delta_true)
        dev_max_err = max(dev_max_err, err)
        dev_rows.append((kp_id, delta_true, delta_rec, err, tol, true_exceed, rec_k["exceed"]))
        if bool(rec_k["exceed"]) != true_exceed:
            flag_mismatch.append(
                f"{kp_id}: 真值偏差 {delta_true * 1000:.1f}mm vs 记录 {delta_rec * 1000:.1f}mm，"
                f"容差 {tol * 1000:.0f}mm，真值超差={true_exceed} 记录超差={rec_k['exceed']}"
            )
        # 失败视角不得出现在 views_used
        failed_vis = {v["view_index"] for v in rec["views"] if v["status"] != "ok"}
        bad_views = set(rec_k.get("views_used", [])) & failed_vis
        if bad_views:
            flag_mismatch.append(f"{kp_id}: 使用了配准失败视角 {sorted(bad_views)}")
    chk.info(f"高质量判定关键点 {len(dev_rows)} 个；因单视/未测留档不判定 {len(skipped_quality)} 个：{skipped_quality}")
    chk.check("偏差数值与独立真值核算一致（最大误差 < %.0fmm）" % (DEV_TOL_M * 1000),
              dev_max_err < DEV_TOL_M,
              f"最大偏差误差 {dev_max_err * 1000:.2f}mm，核对关键点 {len(dev_rows)} 个")
    chk.check("已判定关键点超差标记与真值判定一致（含容差内扰动不误报）",
              not flag_mismatch, "; ".join(flag_mismatch[:8]) if flag_mismatch
              else f"{sum(1 for r in dev_rows if r[5])} 个真值超差点全部正确标记")
    chk.metrics["deviation_max_err_m"] = round(dev_max_err, 6)

    # 种子损伤调度必须全部被内核检出；容差内微扰不得超差
    big_damages = [d["kp_id"] for d in cur_gen.get("damages", []) if d.get("kind") != "minor_within_tolerance"]
    minor_damages = [d["kp_id"] for d in cur_gen.get("damages", []) if d.get("kind") == "minor_within_tolerance"]
    damage_miss = [kid for kid in big_damages
                   if not kp_recs.get(kid, {}).get("judged") or not kp_recs[kid].get("exceed")]
    minor_false = [kid for kid in minor_damages if kp_recs.get(kid, {}).get("exceed")]
    chk.check(f"全部 {len(big_damages)} 个种子损伤点被多视测量并标记超差", not damage_miss,
              f"漏检/未判定 {damage_miss}" if damage_miss else f"损伤点 {big_damages} 全部命中")
    chk.check(f"{len(minor_damages)} 个容差内微扰点未被误报超差", not minor_false,
              f"误报 {minor_false}" if minor_false else f"微扰点 {minor_damages} 均未超差")
    chk.metrics["deviation_rows"] = [
        {"kp_id": r[0], "delta_true_m": round(r[1], 6), "delta_record_m": r[2],
         "err_m": round(r[3], 6), "tolerance_m": r[4], "true_exceed": r[5], "record_exceed": r[6]}
        for r in sorted(dev_rows, key=lambda r: -r[1])
    ]

    # ---- 5. 基准坐标逐字段一致 + 与基准真值接近 ---------------------------
    baseline_store = store.get_baseline()
    baseline_batch = next((b for b in store.list_batches() if b.get("is_baseline")), None)
    base_rec = store.load_batch(baseline_batch["batch_id"]) if baseline_batch else None
    exact_ok = True
    base_truth_err = 0.0
    if baseline_store and base_rec:
        base_rec_kp = {k["kp_id"]: k for k in base_rec["keypoints"]}
        for kid, payload in baseline_store["keypoints"].items():
            rec_xyz = base_rec_kp[kid]["measured_xyz"]
            if list(payload["xyz"]) != list(rec_xyz):
                exact_ok = False
            bt = base_kp_truth[kid]["xyz_true"]
            base_truth_err = max(base_truth_err, float(np.linalg.norm(np.array(payload["xyz"]) - np.array(bt))))
    chk.check("重载基准坐标与写入批次记录逐字段一致", exact_ok and baseline_store is not None)
    chk.check(f"基准测量坐标与基准真值误差 < {DEV_TOL_M * 1000:.0f}mm", base_truth_err < DEV_TOL_M,
              f"最大 {base_truth_err * 1000:.2f}mm")

    # ---- 6. 候选区域统计与排序 ------------------------------------------
    region_errors = []
    covered = set()
    for rank, region in enumerate(rec["regions"], start=1):
        zone = model.zones[region["zone_id"]]
        if abs(zone.tolerance_m - region["tolerance_m"]) > 1e-12:
            region_errors.append(f"{region['region_id']} 容差依据不一致")
        member_deltas = [kp_recs[k]["delta_m"] for k in region["keypoint_ids"]]
        max_ratio = max(d / zone.tolerance_m for d in member_deltas)
        if abs(max_ratio - region["max_exceed_ratio"]) > 0.02:
            region_errors.append(f"{region['region_id']} 超差倍数统计错误 {max_ratio} vs {region['max_exceed_ratio']}")
        if region["priority_rank"] != rank:
            region_errors.append(f"{region['region_id']} 优先级排名不连续")
        covered.update(region["keypoint_ids"])
    exceed_ids = {k["kp_id"] for k in rec["keypoints"] if k.get("exceed")}
    if covered != exceed_ids:
        region_errors.append(f"区域覆盖与超差点集合不一致：缺 {sorted(exceed_ids - covered)}，多 {sorted(covered - exceed_ids)}")
    ranks = [r["priority_rank"] for r in rec["regions"]]
    ratios = [r["max_exceed_ratio"] for r in rec["regions"]]
    sorted_ok = ranks == list(range(1, len(ranks) + 1)) and all(ratios[i] >= ratios[i + 1] - 1e-9 for i in range(len(ratios) - 1))
    chk.check("候选区域容差/统计/成员归属正确且按超差倍数排序",
              not region_errors and sorted_ok, "; ".join(region_errors[:6]) if region_errors
              else f"{len(rec['regions'])} 个区域排序正确")

    # ---- 7. 掩码质量与背景排除 ------------------------------------------
    mask_rows = []
    for seg in rec["segments"]:
        vi = seg["view_index"]
        if seg.get("status") != "ok":
            continue
        lab_truth = np.array(Image.open(cur / "truth" / "masks" / f"labels_view_{vi:02d}.png"))
        our_label_path = Path(rec["work_dir"]) / seg["files"]["label_map"]
        our_labels = np.array(Image.open(our_label_path))
        our_union = our_labels > 0
        ped = np.array(Image.open(cur / "truth" / "masks" / f"ped_view_{vi:02d}.png")) > 0
        tree = np.array(Image.open(cur / "truth" / "masks" / f"tree_view_{vi:02d}.png")) > 0
        ped_hit = int((our_union & ped).sum())
        tree_hit = int((our_union & tree).sum())
        tp = truth_poses[vi]
        rr_truth_geo = rasterize_part_labels(
            model, np.array(tp["R_wc"]), np.array(tp["C_world"]),
            np.array(tp["K"], dtype=np.float64), W, H
        )
        actor_mask = ped | tree
        ious = []
        incomplete_mismatch = []
        for code, part in enumerate(model.parts, start=1):
            ours = our_labels == code
            truth_part = lab_truth == code
            inter = int((ours & truth_part).sum())
            union = int((ours | truth_part).sum())
            ious.append(inter / max(union, 1))
            # 真值遮挡比例：背景演员（行人/树木）落在该部件几何投影内的像素占比
            geo_code = rr_truth_geo.labels == code
            occ_actor = int((actor_mask & geo_code).sum()) / max(int(geo_code.sum()), 1)
            stat = seg["parts"][part.part_id]
            truth_incomplete = occ_actor > 0.18
            if stat["incomplete"] != truth_incomplete:
                incomplete_mismatch.append(
                    f"{part.part_id}(记录 occ={stat['occlusion_ratio']},inc={stat['incomplete']} "
                    f"vs 演员真值 occ={occ_actor:.3f})"
                )
        mean_iou = float(np.mean(ious))
        mask_rows.append(f"v{vi}: meanIoU={mean_iou:.3f} ped_overlap={ped_hit} tree_overlap={tree_hit}")
        chk.check(f"视图 {vi:02d} 部件掩码 IoU", mean_iou >= MASK_IOU_MIN, f"meanIoU={mean_iou:.3f}")
        chk.check(f"视图 {vi:02d} 行人/树木未并入部件掩码",
                  ped_hit <= ACTOR_OVERLAP_MAX_PX and tree_hit <= ACTOR_OVERLAP_MAX_PX,
                  f"ped 重叠 {ped_hit}px，tree 重叠 {tree_hit}px")
        chk.check(f"视图 {vi:02d} 遮挡不完整标记与真值一致", not incomplete_mismatch,
                  "; ".join(incomplete_mismatch) if incomplete_mismatch else "各部件标记一致")
    chk.info("掩码明细：" + "；".join(mask_rows))

    # ---- 8. 局部重算一致性与越界码 --------------------------------------
    sample_kps = [k["kp_id"] for k in rec["keypoints"][:3]]
    rr = recompute_batch(store, batch_id, keypoint_ids=sample_kps)
    cmp = rr["comparison"]
    chk.check("关键点子集局部重算与全量逐点一致", cmp["consistent"],
              f"检查 {cmp['checked_keypoints']} 点，不一致 {cmp['mismatch_count']}")
    rr2 = recompute_batch(store, batch_id, part_ids=["P03"])
    chk.check("部件范围局部重算与全量逐点一致", rr2["comparison"]["consistent"],
              f"受影响部件 {rr2['affected_parts']}，关键点 {len(rr2['expanded_keypoints'])}")
    for bad_kwargs, label in [
        ({"keypoint_ids": ["KP-999"]}, "未知关键点"),
        ({"part_ids": ["P99"]}, "未知部件"),
    ]:
        try:
            recompute_batch(store, batch_id, **bad_kwargs)
            chk.check(f"局部重算{label}返回 E_KEYPOINT", False, "未抛异常")
        except BusinessError as exc:
            chk.check(f"局部重算{label}返回 E_KEYPOINT", exc.code == "E_KEYPOINT", exc.message[:60])

    passed = not chk.failures
    text = "\n".join(chk.lines)
    text += "\n" + ("=" * 60) + "\n"
    text += "验收结论：✅ 全部通过" if passed else f"验收结论：❌ {len(chk.failures)} 项失败：{chk.failures}"
    return {"passed": passed, "text": text, "failures": chk.failures, "metrics": chk.metrics}
