#!/usr/bin/env python3
"""货架陈列联合排序推荐内核入口（纯 NumPy，离线、确定性）。

流程：
  1. 读取生成器写出的固定种子样本与分桶配置；
  2. 构造确定性特征矩阵（分桶边界/品类交叉组合/关联键）；
  3. 训练点击、转化两路 logistic 概率模型（转化仅用 conv_observed=1 的点击样本）；
  4. PAVA 保序校准 + 稀疏桶相邻回退，输出校准对照与可靠度核对；
  5. 权重合成联合分数，产出单点击/联合名次、翻转清单；
  6. 留出集 AUC、分桶校准误差、按陈列层分组 NDCG；
  7. 植入坑位核对、下滑归因；
  8. 轮次快照原子整体替换；若指定 --prev-round 则输出跨轮名次/口径对照。

示例：
  python shelf_kernel.py --seed 20261207 --round r1 \
      --bucket-config data/config/buckets_r1.json
  python shelf_kernel.py --seed 20261207 --round r2 \
      --bucket-config data/config/buckets_r2.json --prev-round r1
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import shelf_core as sc  # noqa: E402


FACE_FIELDS = [
    "face_key", "slot_id", "product_id", "category", "slot_group", "layer_id",
    "height_cm", "eye_level", "left_category", "right_category",
    "exposure_volume", "same_count", "exp_bucket", "height_bucket",
    "image_quality", "text_appeal", "price",
    "click_raw", "click_cal", "conv_raw", "conv_cal",
    "click_cal_bin", "conv_cal_bin", "joint_score",
    "rank_click_raw", "rank_click", "rank_joint",
    "rank_group_click", "rank_group_joint",
    "rel_impression_yield", "rel_cvr_click_smooth",
    "n_all", "n_train", "n_holdout", "n_click_holdout", "n_conv_holdout",
]

HOLDOUT_SCORE_FIELDS = [
    "sample_id", "split", "clicked", "conv_observed", "converted",
    "click_raw", "click_cal", "conv_raw", "conv_cal",
]

FLIP_FIELDS = [
    "face_key", "slot_id", "product_id", "category", "layer_id",
    "rank_click_raw", "rank_click", "rank_joint", "rank_delta", "movement",
    "click_raw", "click_cal", "conv_raw", "conv_cal", "joint_score",
    "is_implanted_pit", "pit_id",
]

CALIB_BIN_FIELDS = [
    "target", "bin_id", "lo", "hi", "count", "actual_freq", "raw_mean_pred",
    "cal_mean_pred", "gap_raw", "gap_cal", "sparse", "fallback",
    "fallback_source_bin", "bin_mapped_value",
]


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="货架陈列联合排序内核（纯 NumPy）")
    ap.add_argument("--seed", type=int, default=sc.SEED_DEFAULT)
    ap.add_argument("--round", dest="round_id", default="r1")
    ap.add_argument("--bucket-config", default="data/config/buckets_r1.json")
    ap.add_argument("--data-dir", default="data")
    ap.add_argument("--samples", default=None, help="可选：直接指定样本 CSV 路径")
    ap.add_argument("--prev-round", default=None, help="上一轮轮次标识，用于跨轮对照")
    ap.add_argument("--w-click", type=float, default=None, help="点击路约束权重（覆盖配置）")
    ap.add_argument("--w-conv", type=float, default=None, help="转化路约束权重（覆盖配置）")
    ap.add_argument("--l2", type=float, default=1e-4)
    return ap.parse_args()


def _bin_of_raw(score: float, n_bins: int = 10) -> int:
    return int(min(max(score, 0.0), 0.999999999) * n_bins)


def run(args: argparse.Namespace) -> tuple[Path, dict]:
    cwd = Path.cwd()
    cfg_path = Path(args.bucket_config)
    if not cfg_path.is_absolute():
        cfg_path = cwd / cfg_path
    config = sc.read_json(cfg_path)
    config_sha = sc.sha256_file(cfg_path)

    data_dir = Path(args.data_dir)
    if not data_dir.is_absolute():
        data_dir = cwd / data_dir
    sample_path = (
        Path(args.samples)
        if args.samples
        else data_dir / "samples" / f"exposures_seed{args.seed}_round{args.round_id}.csv"
    )
    if not sample_path.is_absolute():
        sample_path = cwd / sample_path
    if not sample_path.exists():
        raise FileNotFoundError(
            f"样本文件不存在: {sample_path}；请先运行 shelf_gen.py 生成 seed={args.seed} round={args.round_id}"
        )
    sample_sha = sc.sha256_file(sample_path)
    pit_path = data_dir / "samples" / f"pit_plan_seed{args.seed}_round{args.round_id}.json"
    pit_plan = sc.read_json(pit_path) if pit_path.exists() else None
    pit_sha = sc.sha256_file(pit_path) if pit_path.exists() else None

    print(f"[kernel] 读取样本 {sample_path}")
    rows = sc.read_samples_csv(sample_path)
    train_rows = [r for r in rows if r["split"] == "train"]
    hold_rows = [r for r in rows if r["split"] == "holdout"]
    conv_train_rows = [r for r in train_rows if r["conv_observed"] == 1]
    unobserved_train = sum(1 for r in train_rows if r["conv_observed"] != 1)
    unobserved_hold = sum(1 for r in hold_rows if r["conv_observed"] != 1)
    print(
        f"[kernel] 总样本 {len(rows)}；train {len(train_rows)} / holdout {len(hold_rows)}；"
        f"转化训练仅用点击样本 {len(conv_train_rows)} 行"
        f"（train 未观测转化 {unobserved_train}，holdout 未观测 {unobserved_hold}，均不作负样本）"
    )

    # ---- 特征矩阵 ---------------------------------------------------------
    spec = sc.fit_feature_spec(train_rows, config)
    columns = sc.feature_columns(spec, config)
    X_train = sc.build_X(train_rows, spec, config)
    y_click_train = np.array([r["clicked"] for r in train_rows], dtype=np.float64)
    X_conv_train = sc.build_X(conv_train_rows, spec, config)
    y_conv_train = np.array([r["converted"] for r in conv_train_rows], dtype=np.float64)
    X_hold = sc.build_X(hold_rows, spec, config)
    feature_hash_train = hashlib.sha256(np.ascontiguousarray(X_train).tobytes()).hexdigest()
    print(f"[kernel] 特征维度 d={len(columns)}，训练矩阵 {X_train.shape}，sha256={feature_hash_train[:16]}")

    # ---- 两路模型 ---------------------------------------------------------
    w_click, b_click, loss_click, _ = sc.train_logistic(X_train, y_click_train, l2=args.l2)
    w_conv, b_conv, loss_conv, _ = sc.train_logistic(X_conv_train, y_conv_train, l2=args.l2)
    print(f"[kernel] 点击模型训练完成 final BCE={loss_click:.6f}；转化模型 final BCE={loss_conv:.6f}")

    train_click_raw = sc.predict_logistic(X_train, w_click, b_click)
    train_conv_raw = sc.predict_logistic(X_conv_train, w_conv, b_conv)
    hold_click_raw = sc.predict_logistic(X_hold, w_click, b_click)
    hold_conv_raw = sc.predict_logistic(X_hold, w_conv, b_conv)

    # ---- 保序校准 ---------------------------------------------------------
    iso_click = sc.pava_fit(train_click_raw, y_click_train)
    iso_conv = sc.pava_fit(train_conv_raw, y_conv_train)
    train_click_cal = sc.pava_predict(*iso_click, train_click_raw)
    train_conv_cal = sc.pava_predict(*iso_conv, train_conv_raw)
    hold_click_cal = sc.pava_predict(*iso_click, hold_click_raw)
    hold_conv_cal = sc.pava_predict(*iso_conv, hold_conv_raw)
    cal_click = sc.calibration_report(train_click_raw, y_click_train, train_click_cal, config)
    cal_conv = sc.calibration_report(train_conv_raw, y_conv_train, train_conv_cal, config)
    print(
        f"[kernel] 点击校准可靠度加权偏差 {cal_click['reliability_check']['weighted_gap_raw']:.5f}->"
        f"{cal_click['reliability_check']['weighted_gap_cal']:.5f} "
        f"pass={cal_click['reliability_check']['cal_not_worse']}；"
        f"稀疏回退桶 {len(cal_click['fallback_events'])}"
    )
    print(
        f"[kernel] 转化校准可靠度加权偏差 {cal_conv['reliability_check']['weighted_gap_raw']:.5f}->"
        f"{cal_conv['reliability_check']['weighted_gap_cal']:.5f} "
        f"pass={cal_conv['reliability_check']['cal_not_worse']}；"
        f"稀疏回退桶 {len(cal_conv['fallback_events'])}"
    )

    # ---- 留出集指标 -------------------------------------------------------
    conv_hold_rows = [r for r in hold_rows if r["conv_observed"] == 1]
    conv_hold_idx = [i for i, r in enumerate(hold_rows) if r["conv_observed"] == 1]
    y_click_hold = np.array([r["clicked"] for r in hold_rows], dtype=np.int64)
    y_conv_hold = np.array([r["converted"] for r in conv_hold_rows], dtype=np.int64)
    h_conv_raw_sub = hold_conv_raw[conv_hold_idx]
    h_conv_cal_sub = hold_conv_cal[conv_hold_idx]

    metrics = {
        "schema": "shelf-kernel-metrics-v1",
        "kernel_version": sc.KERNEL_VERSION,
        "round": args.round_id,
        "seed": args.seed,
        "inputs": {
            "samples_csv": str(sample_path),
            "bucket_config": str(cfg_path),
            "pit_plan_json": str(pit_path) if pit_plan else None,
        },
        "input_sha256": {
            "samples_csv": sample_sha,
            "bucket_config": config_sha,
            "pit_plan_json": pit_sha,
        },
        "counts": {
            "total_samples": len(rows),
            "train": len(train_rows),
            "holdout": len(hold_rows),
            "click_train": int(y_click_train.sum()),
            "click_holdout": int(y_click_hold.sum()),
            "conversion_train_observed": len(conv_train_rows),
            "conversion_train_positive": int(y_conv_train.sum()),
            "conversion_holdout_observed": len(conv_hold_rows),
            "conversion_holdout_positive": int(y_conv_hold.sum()),
            "conversion_unobserved_train": unobserved_train,
            "conversion_unobserved_holdout": unobserved_hold,
        },
        "feature_matrix_sha256": {"X_train": feature_hash_train, "columns": columns},
        "click": {
            "auc_raw": sc.auc_score(y_click_hold, hold_click_raw),
            "auc_cal": sc.auc_score(y_click_hold, hold_click_cal),
            "ece_fixed10_raw": sc.ece_fixed(y_click_hold, hold_click_raw),
            "ece_fixed10_cal": sc.ece_fixed(y_click_hold, hold_click_cal),
            "ece_quantile10_raw": sc.ece_quantile(y_click_hold, hold_click_raw),
            "ece_quantile10_cal": sc.ece_quantile(y_click_hold, hold_click_cal),
            "brier_raw": sc.brier_score(y_click_hold, hold_click_raw),
            "brier_cal": sc.brier_score(y_click_hold, hold_click_cal),
        },
        "conversion": {
            "auc_raw": sc.auc_score(y_conv_hold, h_conv_raw_sub),
            "auc_cal": sc.auc_score(y_conv_hold, h_conv_cal_sub),
            "ece_fixed10_raw": sc.ece_fixed(y_conv_hold, h_conv_raw_sub),
            "ece_fixed10_cal": sc.ece_fixed(y_conv_hold, h_conv_cal_sub),
            "ece_quantile10_raw": sc.ece_quantile(y_conv_hold, h_conv_raw_sub),
            "ece_quantile10_cal": sc.ece_quantile(y_conv_hold, h_conv_cal_sub),
            "brier_raw": sc.brier_score(y_conv_hold, h_conv_raw_sub),
            "brier_cal": sc.brier_score(y_conv_hold, h_conv_cal_sub),
        },
    }
    metrics["calibration_check"] = {
        "click": {
            "calibration_set_reliability": cal_click["reliability_check"],
            "holdout_ece_fixed10": {
                "raw": metrics["click"]["ece_fixed10_raw"],
                "calibrated": metrics["click"]["ece_fixed10_cal"],
                "cal_not_worse": bool(
                    metrics["click"]["ece_fixed10_cal"] <= metrics["click"]["ece_fixed10_raw"] + 1e-12
                ),
            },
            "holdout_ece_quantile10": {
                "raw": metrics["click"]["ece_quantile10_raw"],
                "calibrated": metrics["click"]["ece_quantile10_cal"],
                "cal_not_worse": bool(
                    metrics["click"]["ece_quantile10_cal"]
                    <= metrics["click"]["ece_quantile10_raw"] + 1e-12
                ),
            },
            "fallback_events": cal_click["fallback_events"],
        },
        "conversion": {
            "calibration_set_reliability": cal_conv["reliability_check"],
            "holdout_ece_fixed10": {
                "raw": metrics["conversion"]["ece_fixed10_raw"],
                "calibrated": metrics["conversion"]["ece_fixed10_cal"],
                "cal_not_worse": bool(
                    metrics["conversion"]["ece_fixed10_cal"]
                    <= metrics["conversion"]["ece_fixed10_raw"] + 1e-12
                ),
            },
            "holdout_ece_quantile10": {
                "raw": metrics["conversion"]["ece_quantile10_raw"],
                "calibrated": metrics["conversion"]["ece_quantile10_cal"],
                "cal_not_worse": bool(
                    metrics["conversion"]["ece_quantile10_cal"]
                    <= metrics["conversion"]["ece_quantile10_raw"] + 1e-12
                ),
            },
            "fallback_events": cal_conv["fallback_events"],
        },
    }

    # ---- 候选排面（商品×陈列位）打分与排序 -------------------------------
    faces = sc.aggregate_faces(rows)
    for f in faces:
        f["slot_group"] = f["layer_id"]
        f["same_count"] = int(f["category"] == f["left_category"]) + int(
            f["category"] == f["right_category"]
        )
        f["exp_bucket"] = sc.assign_bin(f["exposure_volume"], config["exposure_edges"])
        f["height_bucket"] = sc.assign_bin(f["height_cm"], config["height_edges_cm"])
    X_face = sc.build_X(faces, spec, config)
    feature_hash_face = hashlib.sha256(np.ascontiguousarray(X_face).tobytes()).hexdigest()
    metrics["feature_matrix_sha256"]["X_faces"] = feature_hash_face

    face_click_raw = sc.predict_logistic(X_face, w_click, b_click)
    face_conv_raw = sc.predict_logistic(X_face, w_conv, b_conv)
    face_click_cal = sc.pava_predict(*iso_click, face_click_raw)
    face_conv_cal = sc.pava_predict(*iso_conv, face_conv_raw)

    w_click_cfg = float(config.get("ranking", {}).get("w_click", 0.35))
    w_conv_cfg = float(config.get("ranking", {}).get("w_conv", 0.65))
    if args.w_click is not None or args.w_conv is not None:
        w_click_cfg = float(args.w_click if args.w_click is not None else w_click_cfg)
        w_conv_cfg = float(args.w_conv if args.w_conv is not None else w_conv_cfg)
    weight_sum = w_click_cfg + w_conv_cfg
    w_click_use = w_click_cfg / weight_sum
    w_conv_use = w_conv_cfg / weight_sum
    joint = w_click_use * face_click_cal + w_conv_use * face_conv_cal

    keys = [f["face_key"] for f in faces]
    rank_click_raw = sc.ordinal_ranks(face_click_raw, keys)
    rank_click = sc.ordinal_ranks(face_click_cal, keys)
    rank_joint = sc.ordinal_ranks(joint, keys)

    pit_face_ids = set()
    pit_id_by_face: dict[str, str] = {}
    if pit_plan:
        for p in pit_plan["pits"]:
            pit_face_ids.add(p["face_key"])
            pit_id_by_face[p["face_key"]] = p["pit_id"]

    for i, f in enumerate(faces):
        f["click_raw"] = float(face_click_raw[i])
        f["click_cal"] = float(face_click_cal[i])
        f["conv_raw"] = float(face_conv_raw[i])
        f["conv_cal"] = float(face_conv_cal[i])
        f["click_cal_bin"] = _bin_of_raw(f["click_raw"], int(config["calibration"]["n_bins"]))
        f["conv_cal_bin"] = _bin_of_raw(f["conv_raw"], int(config["calibration"]["n_bins"]))
        f["joint_score"] = float(joint[i])
        f["rank_click_raw"] = rank_click_raw[i]
        f["rank_click"] = rank_click[i]
        f["rank_joint"] = rank_joint[i]

    # 分组内名次
    for gid in sorted({f["slot_group"] for f in faces}):
        members = [f for f in faces if f["slot_group"] == gid]
        gkeys = [f["face_key"] for f in members]
        rc = sc.ordinal_ranks([f["click_cal"] for f in members], gkeys)
        rj = sc.ordinal_ranks([f["joint_score"] for f in members], gkeys)
        for f, a, b in zip(members, rc, rj):
            f["rank_group_click"] = a
            f["rank_group_joint"] = b

    faces_by_key = {f["face_key"]: f for f in faces}

    # ---- 分组 NDCG 与排序对照 ---------------------------------------------
    group_block = sc.grouped_ndcg(faces, "click_cal", "joint_score", config)
    exp_bucket_block = sc.grouped_ndcg_by(
        faces, "exp_bucket", "click_cal", "joint_score", config
    )
    height_bucket_block = sc.grouped_ndcg_by(
        faces, "height_bucket", "click_cal", "joint_score", config
    )
    gains_all = np.array([f["rel_impression_yield"] for f in faces])
    global_ndcg = {
        "click_ndcg_at10": sc.ndcg_at_k(face_click_cal, gains_all, keys, k=int(config["metrics"]["ndcg_k"])),
        "joint_ndcg_at10": sc.ndcg_at_k(joint, gains_all, keys, k=int(config["metrics"]["ndcg_k"])),
        "click_ndcg_all": sc.ndcg_at_k(face_click_cal, gains_all, keys, k=None),
        "joint_ndcg_all": sc.ndcg_at_k(joint, gains_all, keys, k=None),
    }
    # 约束权重敏感性：在同一组校准分数上扫描 w_conv，观察分组 NDCG 与坑位压制的权衡
    weight_grid = [0.3, 0.5, 0.65, 0.8, 0.9, 1.0]
    weight_sensitivity = []
    for w_conv_grid in weight_grid:
        w_click_grid = 1.0 - w_conv_grid
        joint_grid = w_click_grid * face_click_cal + w_conv_grid * face_conv_cal
        for f, v in zip(faces, joint_grid):
            f[f"_joint_sens_{w_conv_grid:.2f}"] = float(v)
        grid_block = sc.grouped_ndcg_by(
            faces, "slot_group", "click_cal", f"_joint_sens_{w_conv_grid:.2f}", config
        )
        weight_sensitivity.append(
            {
                "w_click": round(w_click_grid, 2),
                "w_conv": round(w_conv_grid, 2),
                "global_click_ndcg_at10": round(
                    sc.ndcg_at_k(face_click_cal, gains_all, keys, k=int(config["metrics"]["ndcg_k"])), 8
                ),
                "global_joint_ndcg_at10": round(
                    sc.ndcg_at_k(joint_grid, gains_all, keys, k=int(config["metrics"]["ndcg_k"])), 8
                ),
                "worse_groups_at10": grid_block["worse_groups_at10"],
                "groups": grid_block["groups"],
            }
        )
    metrics["ranking"] = {
        "weights_config": {"w_click": w_click_cfg, "w_conv": w_conv_cfg},
        "weights_normalized_used": {"w_click": round(w_click_use, 6), "w_conv": round(w_conv_use, 6)},
        "score_formula": "joint = w_click*click_calibrated + w_conv*conv_calibrated",
        "n_faces": len(faces),
        "relevance": group_block["relevance"],
        "global_ndcg": {k: round(v, 8) for k, v in global_ndcg.items()},
        "group_ndcg": group_block,
        "group_ndcg_by_exposure_bucket": exp_bucket_block,
        "group_ndcg_by_height_bucket": height_bucket_block,
        "weight_sensitivity": weight_sensitivity,
        "flip_count": sum(1 for f in faces if f["rank_joint"] != f["rank_click"]),
        "pushed_down_count": sum(1 for f in faces if f["rank_joint"] > f["rank_click"]),
        "moved_up_count": sum(1 for f in faces if f["rank_joint"] < f["rank_click"]),
    }

    # ---- 翻转清单 ---------------------------------------------------------
    flip_rows = []
    for f in sorted(faces, key=lambda x: x["rank_click"]):
        delta = int(f["rank_joint"] - f["rank_click"])
        movement = "pushed_down" if delta > 0 else ("moved_up" if delta < 0 else "same")
        flip_rows.append(
            {
                "face_key": f["face_key"],
                "slot_id": f["slot_id"],
                "product_id": f["product_id"],
                "category": f["category"],
                "layer_id": f["layer_id"],
                "rank_click_raw": f["rank_click_raw"],
                "rank_click": f["rank_click"],
                "rank_joint": f["rank_joint"],
                "rank_delta": delta,
                "movement": movement,
                "click_raw": round(f["click_raw"], 6),
                "click_cal": round(f["click_cal"], 6),
                "conv_raw": round(f["conv_raw"], 6),
                "conv_cal": round(f["conv_cal"], 6),
                "joint_score": round(f["joint_score"], 6),
                "is_implanted_pit": f["face_key"] in pit_face_ids,
                "pit_id": pit_id_by_face.get(f["face_key"], ""),
            }
        )

    # ---- 坑位核对 ---------------------------------------------------------
    pit_check = sc.evaluate_pit_plan(pit_plan, faces_by_key)
    metrics["pit_check_summary"] = {
        "available": pit_check["available"],
        "round_role": pit_check.get("round_role"),
        "all_pits_depressed": pit_check["all_pits_depressed"],
        "mean_rank_click": pit_check.get("mean_rank_click"),
        "mean_rank_joint": pit_check.get("mean_rank_joint"),
        "n_pits": pit_check.get("n_pits"),
        "n_present": pit_check.get("n_present"),
    }

    # ---- 归因（被压低 >=2 名的排面） --------------------------------------
    depressed = [f for f in faces if f["rank_joint"] - f["rank_click"] >= 2]
    attr_rows = sc.build_attribution(
        depressed, faces, train_rows, spec, config, (w_conv, b_conv)
    )
    attr_md = sc.attribution_markdown(attr_rows) if attr_rows else "# 无显著下压排面\n"
    attr_by_face = {a["face_key"]: a for a in attr_rows}
    pit_attr_alignment: list[dict] = []
    if pit_plan:
        for pit in pit_plan["pits"]:
            a = attr_by_face.get(pit["face_key"])
            planted = pit["mechanism"]
            if pit_plan.get("round_role") == "adjusted" and pit.get("adjustment_applied"):
                # 调整后同类邻接已被拆除：稀释机制消失，残留的主导结构因素是视线层高
                expected_cause = (
                    "layer_height" if pit.get("same_category_neighbors", 0) == 0 else planted
                )
            else:
                expected_cause = planted
            pit_attr_alignment.append(
                {
                    "pit_id": pit["pit_id"],
                    "planted_mechanism": pit["mechanism"],
                    "expected_current_cause": expected_cause,
                    "face_key": pit["face_key"],
                    "attributed_cause": a["dominant_cause"] if a else "not_in_depressed_list",
                    "dilution_evidence_score": a["support"]["dilution_evidence_score"] if a else None,
                    "layer_evidence_score": a["support"]["layer_evidence_score"] if a else None,
                    "mechanism_match": bool(a and a["dominant_cause"] == expected_cause),
                }
            )
    metrics["pit_attribution_alignment"] = pit_attr_alignment
    attr_csv_rows = []
    for a in attr_rows:
        row = {k: v for k, v in a.items() if k != "support"}
        row["support_json"] = json.dumps(a["support"], ensure_ascii=False)
        attr_csv_rows.append(row)

    # ---- 跨轮对照 ---------------------------------------------------------
    round_diff = None
    round_diff_md = None
    if args.prev_round:
        round_diff = sc.build_round_diff(
            data_dir, args.prev_round, args.round_id, faces, config, config_sha
        )
        round_diff_md = sc.round_diff_markdown(round_diff)
        print(
            f"[kernel] 跨轮对照 {args.prev_round} -> {args.round_id}："
            f"上下文变化 {round_diff['summary']['n_slots_context_changed']} 槽，"
            f"口径桶漂移 {round_diff['summary']['n_slots_bucket_caliber_shift']} 槽，"
            f"来源计数 {round_diff['summary']['change_source_counts']}"
        )

    # ---- 原子快照写入 -----------------------------------------------------
    snap_dir = sc.snapshot_dir_for(data_dir, args.round_id)
    writer = sc.SnapshotWriter(snap_dir)

    writer.write_json("bucket_config.json", config)
    writer.write_json("feature_spec.json", spec)
    writer.write_json(
        "model_click.json",
        {"columns": columns, "w": w_click.tolist(), "b": b_click, "final_loss": loss_click},
    )
    writer.write_json(
        "model_conv.json",
        {"columns": columns, "w": w_conv.tolist(), "b": b_conv, "final_loss": loss_conv},
    )
    writer.write_json("calibration_click.json", cal_click)
    writer.write_json("calibration_conv.json", cal_conv)
    cal_bin_rows = []
    for target, rep in (("click", cal_click), ("conversion", cal_conv)):
        for b in rep["bins"]:
            cal_bin_rows.append({"target": target, **b})
    writer.write_csv("calibration_bins.csv", cal_bin_rows, CALIB_BIN_FIELDS)

    holdout_csv_rows = []
    for i, r in enumerate(hold_rows):
        holdout_csv_rows.append(
            {
                "sample_id": r["sample_id"],
                "split": r["split"],
                "clicked": r["clicked"],
                "conv_observed": r["conv_observed"],
                "converted": "" if r["converted"] is None else r["converted"],
                "click_raw": float(hold_click_raw[i]),
                "click_cal": float(hold_click_cal[i]),
                "conv_raw": float(hold_conv_raw[i]),
                "conv_cal": float(hold_conv_cal[i]),
            }
        )
    writer.write_csv("holdout_scores.csv", holdout_csv_rows, HOLDOUT_SCORE_FIELDS)
    writer.write_csv("face_ranking.csv", faces, FACE_FIELDS)
    writer.write_csv("flips.csv", flip_rows, FLIP_FIELDS)
    writer.write_json("pit_check.json", pit_check)
    writer.write_json("attribution.json", attr_rows)
    writer.write_json("pit_attribution.json", pit_attr_alignment)
    writer.write_csv(
        "attribution.csv",
        attr_csv_rows,
        ["face_key", "slot_id", "product_id", "category", "layer_id", "rank_click",
         "rank_joint", "rank_delta", "click_cal", "conv_cal", "joint_score",
         "dominant_cause", "support_json"],
    )
    writer.write_text("attribution.md", attr_md)
    writer.write_json("metrics.json", metrics)
    if round_diff is not None:
        writer.write_json("round_diff.json", round_diff)
        diff_csv_fields = list(round_diff["slot_diff"][0].keys()) if round_diff["slot_diff"] else []
        writer.write_csv("round_diff.csv", round_diff["slot_diff"], diff_csv_fields)
        writer.write_text("round_diff.md", round_diff_md or "")

    report = build_console_report(args, config, metrics, cal_click, cal_conv, group_block,
                                  flip_rows, pit_check, attr_rows, round_diff, pit_attr_alignment)
    writer.write_text("report.txt", report)

    manifest = {
        "schema": "round-snapshot-manifest-v1",
        "round_id": args.round_id,
        "seed": args.seed,
        "kernel_version": sc.KERNEL_VERSION,
        "committed_utc": datetime.now(timezone.utc).isoformat(),
        "replace_semantics": "atomic_full_directory_replace",
        "prev_round": args.prev_round,
        "config_path": str(cfg_path),
        "config_sha256": config_sha,
        "sample_path": str(sample_path),
        "sample_sha256": sample_sha,
        "pit_plan_path": str(pit_path) if pit_plan else None,
        "pit_plan_sha256": pit_sha,
        "feature_matrix_sha256": metrics["feature_matrix_sha256"],
        "cli": {"w_click": args.w_click, "w_conv": args.w_conv, "l2": args.l2},
    }
    snap_path = writer.commit(manifest)
    sc.update_snapshot_index(data_dir, args.round_id, manifest)

    print(report)
    print(f"[kernel] 轮次快照已整体写入: {snap_path}")
    return snap_path, metrics


def _fmt(v: float | None, nd: int = 4) -> str:
    if v is None:
        return "NA"
    return f"{v:.{nd}f}"


def build_console_report(args, config, metrics, cal_click, cal_conv, group_block,
                         flip_rows, pit_check, attr_rows, round_diff,
                         pit_attr_alignment=None) -> str:
    lines: list[str] = []
    bar = "=" * 78
    lines.append(bar)
    lines.append(f"货架联合排序内核报告 | 轮次 {args.round_id} | seed={args.seed} | kernel {sc.KERNEL_VERSION}")
    lines.append(bar)
    c = metrics["counts"]
    lines.append(
        f"样本：总 {c['total_samples']} / train {c['train']} / holdout {c['holdout']}；"
        f"转化训练样本(仅点击) {c['conversion_train_observed']}，"
        f"未观测转化排除 {c['conversion_unobserved_train'] + c['conversion_unobserved_holdout']}"
    )
    lines.append("")
    lines.append("【留出集指标】")
    lines.append(
        f"  点击路     AUC(raw)={_fmt(metrics['click']['auc_raw'])}  AUC(cal)={_fmt(metrics['click']['auc_cal'])}"
        f" | ECE固定10桶 raw={_fmt(metrics['click']['ece_fixed10_raw'])} cal={_fmt(metrics['click']['ece_fixed10_cal'])}"
        f" | ECE分位10桶 cal={_fmt(metrics['click']['ece_quantile10_cal'])}"
    )
    lines.append(
        f"  转化路(点击子集) AUC(raw)={_fmt(metrics['conversion']['auc_raw'])} "
        f"AUC(cal)={_fmt(metrics['conversion']['auc_cal'])}"
        f" | ECE固定10桶 raw={_fmt(metrics['conversion']['ece_fixed10_raw'])} "
        f"cal={_fmt(metrics['conversion']['ece_fixed10_cal'])}"
        f" | ECE分位10桶 cal={_fmt(metrics['conversion']['ece_quantile10_cal'])}"
    )
    for name, sec, rep in (("点击", "click", cal_click), ("转化", "conversion", cal_conv)):
        rc = rep["reliability_check"]
        fb = ", ".join(
            f"桶{e['bin_id']}(n={e['count']})→回退桶{e['fallback_source_bin']}"
            for e in rep["fallback_events"]
        ) or "无（各桶样本充足）"
        lines.append(
            f"  校准[{name}] 校准集分桶加权偏差 {rc['weighted_gap_raw']:.5f}→{rc['weighted_gap_cal']:.5f}"
            f"（不增大={rc['cal_not_worse']}）；稀疏回退：{fb}"
        )
        he = metrics["calibration_check"][sec]["holdout_ece_fixed10"]
        hq = metrics["calibration_check"][sec]["holdout_ece_quantile10"]
        lines.append(
            f"  校准[{name}] 留出集 ECE 固定10桶 {he['raw']:.5f}→{he['calibrated']:.5f}"
            f"（校准后不增大={he['cal_not_worse']}）；分位10桶 {hq['raw']:.5f}→{hq['calibrated']:.5f}"
            f"（不增大={hq['cal_not_worse']}）"
        )
    lines.append("")
    rk = metrics["ranking"]
    lines.append(
        f"【联合排序】权重 w_click={rk['weights_normalized_used']['w_click']} "
        f"w_conv={rk['weights_normalized_used']['w_conv']}；候选排面 {rk['n_faces']} 个；"
        f"名次变动 {rk['flip_count']} 个（下压 {rk['pushed_down_count']} / 上移 {rk['moved_up_count']}）"
    )
    g = rk["global_ndcg"]
    lines.append(
        f"  全局 NDCG@{config['metrics']['ndcg_k']}：单点击 {g['click_ndcg_at10']:.4f} → 联合 {g['joint_ndcg_at10']:.4f}；"
        f"NDCG(all) {g['click_ndcg_all']:.4f} → {g['joint_ndcg_all']:.4f}"
    )
    lines.append("  分组 NDCG 对照（按陈列层高分组，相关度=留出集每曝光转化数）：")
    lines.append("    分组        排面数  点击NDCG@10  联合NDCG@10   Δ        联合变差")
    for grp in group_block["groups"]:
        lines.append(
            f"    {grp['group']:<10}  {grp['n_faces']:>4}   {grp['click_ndcg_at10']: .4f}      "
            f"{grp['joint_ndcg_at10']: .4f}   {grp['delta_at10']:+.4f}   "
            f"{'是' if grp['joint_worse_at10'] else '否'}"
        )
    lines.append(
        f"  >> 转化约束下 NDCG@10 变差的分组：{group_block['worse_groups_at10'] or '无'}"
        f"；NDCG(all) 变差分组：{group_block['worse_groups_all'] or '无'}"
    )
    for view_name, block in (
        ("曝光量分桶", metrics["ranking"].get("group_ndcg_by_exposure_bucket")),
        ("层高分桶(分位点)", metrics["ranking"].get("group_ndcg_by_height_bucket")),
    ):
        if block:
            detail = "，".join(
                f"{g['group']}: Δ{g['delta_at10']:+.3f}{'[变差]' if g['joint_worse_at10'] else ''}"
                for g in block["groups"]
            )
            lines.append(
                f"  分组视角[{view_name}] 变差组={block['worse_groups_at10'] or '无'}；{detail}"
            )
    lines.append("  约束权重敏感性（w_conv 扫描，层分组宏观/全局 NDCG@10 与变差层）：")
    for s in metrics["ranking"].get("weight_sensitivity", []):
        lines.append(
            f"    w_conv={s['w_conv']:<4} 全局 {s['global_click_ndcg_at10']:.3f}→"
            f"{s['global_joint_ndcg_at10']:.3f}；变差层={s['worse_groups_at10'] or '无'}"
        )
    lines.append("")
    lines.append("【植入坑位核对】")
    if pit_check["available"]:
        for d in pit_check["details"]:
            if d.get("status") == "face_absent_in_round_snapshot":
                lines.append(f"  - {d['pit_id']} {d['face_key']}: 本轮快照无此排面（布局已调整）")
                continue
            flag = "下压✓" if d["depressed"] else "未下压✗"
            lines.append(
                f"  - {d['pit_id']} [{d['mechanism']}] {d['slot_id']}|{d['product_id']}: "
                f"点击名次 {d['rank_click']} → 联合名次 {d['rank_joint']} "
                f"(Δ={d['rank_delta_joint_minus_click']:+d}) {flag}；"
                f"click_cal={d['click_cal']:.3f} conv_cal={d['conv_cal']:.3f}"
            )
        lines.append(
            f"  >> 全部植入坑位被压低：{pit_check['all_pits_depressed']}；"
            f"平均名次 {pit_check.get('mean_rank_click')} → {pit_check.get('mean_rank_joint')}"
        )
    else:
        lines.append("  未提供坑位计划文件，跳过坑位核对。")
    lines.append("")
    lines.append("【下滑归因 Top】")
    cause_cn = {"adjacency_dilution": "邻接稀释", "layer_height": "层高不利", "mixed": "混合"}
    for a in attr_rows[:8]:
        lines.append(
            f"  - {a['face_key']}: 名次 {a['rank_click']}→{a['rank_joint']} "
            f"({a['rank_delta']:+d}) 主导={cause_cn[a['dominant_cause']]} "
            f"(稀释证据 {a['support']['dilution_evidence_score']}, 层高证据 {a['support']['layer_evidence_score']})"
        )
    if pit_attr_alignment:
        lines.append("")
        lines.append("【植入坑位归因与植入机制对照】")
        mech_cn = {"adjacency_dilution": "邻接稀释", "layer_height": "层高不利", "mixed": "混合"}
        for pa in pit_attr_alignment:
            match = "一致✓" if pa["mechanism_match"] else "不一致✗"
            lines.append(
                f"  - {pa['pit_id']}: 植入机制={mech_cn.get(pa['planted_mechanism'], pa['planted_mechanism'])}"
                f"（本轮预期={mech_cn.get(pa['expected_current_cause'], pa['expected_current_cause'])}）；"
                f"模型归因={mech_cn.get(pa['attributed_cause'], pa['attributed_cause'])} {match}；"
                f"证据分 稀释={pa['dilution_evidence_score']} 层高={pa['layer_evidence_score']}"
            )
    if round_diff is not None:
        s = round_diff["summary"]
        lines.append("")
        lines.append(f"【跨轮对照 {s['prev_round']}→{s['curr_round']}】")
        lines.append(
            f"  配置版本变化={s['config_version_changed']}；上下文变化槽位={s['n_slots_context_changed']}；"
            f"口径桶漂移槽位={s['n_slots_bucket_caliber_shift']}"
        )
        lines.append(f"  变动来源计数：{s['change_source_counts']}")
    lines.append(bar)
    return "\n".join(lines) + "\n"


def main() -> int:
    args = parse_args()
    try:
        _snap, _metrics = run(args)
    except Exception as exc:  # noqa: BLE001
        print(f"[kernel] 运行失败: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
