#!/usr/bin/env python3
"""独立验收：真值核对、折内变换重建、近邻相似度重算、准确率/选核复核、批次隔离。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ski_biomech.config import ROOT, Config
from ski_biomech.database import AnalysisDB
from ski_biomech.generator import build_synthetic_dataset, generate_biomech
from ski_biomech.transforms import rebuild_pca_matrix


PASS = 0
FAIL = 0


def check(name: str, condition: bool, detail: str = "") -> None:
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  [PASS] {name}" + (f" — {detail}" if detail else ""))
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f" — {detail}" if detail else ""))


def inline_kernel(X: np.ndarray, Y: np.ndarray, family: str, params: dict) -> np.ndarray:
    if family == "linear":
        return X @ Y.T
    if family == "poly":
        base = float(params["gamma"]) * (X @ Y.T) + float(params.get("coef0", 1.0))
        return np.power(base, int(params["degree"]))
    if family == "rbf":
        x_sq = np.sum(X * X, axis=1)[:, None]
        y_sq = np.sum(Y * Y, axis=1)[None, :]
        sq = np.maximum(x_sq + y_sq - 2.0 * (X @ Y.T), 0.0)
        return np.exp(-float(params["gamma"]) * sq)
    raise ValueError(family)


def topk_order(sims_row: np.ndarray, k: int) -> np.ndarray:
    return np.argsort(-sims_row, kind="stable")[:k]


def verify_batch(db: AnalysisDB, batch_id: str) -> None:
    print(f"\n=== 验收批次 {batch_id} ===")
    batch = db.get_batch(batch_id)
    snapshot = json.loads(batch["config_json"])
    artifact_dir = Path(batch["artifact_dir"])
    samples_npz = Path(db.get_selected_config(batch_id)["samples_npz_path"])
    if not samples_npz.is_absolute():
        samples_npz = ROOT / samples_npz
    data = np.load(samples_npz, allow_pickle=False)
    sample_ids = [str(v) for v in data["sample_ids"]]
    actions = np.asarray([str(v) for v in data["actions"]])
    grades = np.asarray([str(v) for v in data["grades"]])
    check("样本数与批次记录一致", len(sample_ids) == batch["n_samples"], f"{len(sample_ids)} vs {batch['n_samples']}")
    check("每样本均有动作类别与档位真值",
          set(np.unique(actions)) <= {"turn", "emergency_stop", "downhill"}
          and set(np.unique(grades)) <= {"pass", "needs_improvement"},
          f"actions={sorted(set(actions))}, grades={sorted(set(grades))}")

    print(" [1] 固定种子生成可复现且内嵌真值一致")
    dataset_src = snapshot["dataset"]
    if batch["dataset_kind"] == "biomech":
        cfg = Config.from_dict(dataset_src["config"])
        regenerated = generate_biomech(cfg, seed=int(dataset_src["seed"]), n_samples=int(batch["n_samples"]))
    else:
        regenerated = build_synthetic_dataset(
            batch["dataset_kind"],
            int(dataset_src["seed"]),
            n_samples=int(dataset_src["n_samples"]),
            n_features=int(dataset_src["n_features"]),
            latent_dim=int(dataset_src.get("latent_dim", 4)),
        )
    check("重生成特征矩阵与保存矩阵逐元素一致", np.array_equal(regenerated.X, data["X"]),
          f"shape={data['X'].shape}")
    check("重生成样本编号/标签与保存一致",
          regenerated.sample_ids == sample_ids
          and list(regenerated.actions) == list(actions)
          and list(regenerated.grades) == list(grades))
    db_samples = {r["sample_id"]: (r["action"], r["grade"]) for r in db.get_samples(batch_id)}
    check("数据库 samples 表真值与 npz 一致",
          all(db_samples[sid] == (actions[i], grades[i]) for i, sid in enumerate(sample_ids)))

    print(" [2] 统一分层划分与折内变换重建")
    splits = db.get_splits(batch_id)
    check("CV 折数与配置一致", len(splits) == batch["cv_splits"], f"{len(splits)} 折")
    all_val: list[int] = []
    fold_info: dict[int, dict] = {}
    for row in splits:
        tr = json.loads(row["train_indices_json"])
        va = json.loads(row["val_indices_json"])
        check(f"第 {row['fold'] + 1} 折训练/验证无重叠且并集为全体",
              not (set(tr) & set(va)) and len(tr) + len(va) == len(sample_ids))
        all_val.extend(va)
        fold_info[row["fold"]] = {"train": tr, "val": va}
    check("各折验证集恰好覆盖全部样本一次", sorted(all_val) == list(range(len(sample_ids))))

    matrix_dir = artifact_dir / "matrices"
    evidence_ok = True
    sim_max_err = 0.0
    recompute_pred_ok = True
    for fold in range(batch["cv_splits"]):
        fp = matrix_dir / f"fold_{fold}.npz"
        check(f"折矩阵文件存在 fold_{fold}.npz", fp.exists())
        if not fp.exists():
            continue
        z = np.load(fp, allow_pickle=False)
        stats = {
            "scaler_mean": z["scaler_mean"], "scaler_scale": z["scaler_scale"],
            "pca_mean": z["pca_mean"], "components": z["components"],
            "explained_variance": z["explained_variance"],
            "n_components": int(z["n_components"]),
            "whiten_scale": z["whiten_scale"] if z["whiten_scale"].size > 0 else None,
        }
        raw_train = data["X"][np.asarray(fold_info[fold]["train"])]
        raw_val = data["X"][np.asarray(fold_info[fold]["val"])]
        rebuilt_tr = rebuild_pca_matrix(raw_train, stats)
        rebuilt_va = rebuild_pca_matrix(raw_val, stats)
        err_tr = float(np.max(np.abs(rebuilt_tr - z["X_train"])))
        err_va = float(np.max(np.abs(rebuilt_va - z["X_val"])))
        check(f"fold {fold} PCA 矩阵可由原始特征+折统计量重建",
              max(err_tr, err_va) < 1e-9, f"max_err={max(err_tr, err_va):.2e}")
        resolved = json.loads(str(z["resolved_params_json"]))
        val_ids = [str(v) for v in z["val_ids"]]
        train_ids = [str(v) for v in z["train_ids"]]
        db_ev = db.get_all_evidence(batch_id)
        for cid, params in resolved.items():
            family = cid.split(":", 1)[0]
            k = batch["knn_k"]
            Kval = inline_kernel(z["X_val"], z["X_train"], family, params)
            ev_rows = [r for r in db_ev if r["config_id"] == cid and r["fold"] == fold]
            by_query: dict[str, list] = {}
            for r in ev_rows:
                by_query.setdefault(r["query_sample_id"], []).append(r)
            if len(by_query) != len(val_ids):
                evidence_ok = False
            for q, qid in enumerate(val_ids):
                order = topk_order(Kval[q], k)
                rows_q = sorted(by_query.get(qid, []), key=lambda r: r["neighbor_rank"])
                if len(rows_q) != k:
                    evidence_ok = False
                    continue
                for rank, (pos, row) in enumerate(zip(order, rows_q), start=1):
                    expected_id = train_ids[int(pos)]
                    expected_sim = float(Kval[q, pos])
                    sim_max_err = max(sim_max_err, abs(expected_sim - row["neighbor_similarity"]))
                    if row["neighbor_rank"] != rank or row["neighbor_sample_id"] != expected_id:
                        evidence_ok = False
                    if not np.isclose(expected_sim, row["neighbor_similarity"], rtol=1e-9, atol=1e-9):
                        evidence_ok = False
            pred_rows = {r["sample_id"]: r for r in db.get_predictions(batch_id, cid)}
            for q, qid in enumerate(val_ids):
                order = topk_order(Kval[q], k)
                pr = pred_rows.get(qid)
                if pr is None:
                    recompute_pred_ok = False
                    continue
                db_ids = json.loads(pr["neighbor_ids_json"])
                recomputed_ids = [train_ids[int(p)] for p in order]
                if db_ids != recomputed_ids:
                    recompute_pred_ok = False
    check("逐样本 top-k 近邻编号与相似度可独立重算一致", evidence_ok,
          f"相似度最大绝对误差={sim_max_err:.2e}")
    check("predictions 表近邻编号与重算排序一致", recompute_pred_ok)

    print(" [3] 准确率与选核规则复核")
    acc_rows = db.get_accuracy(batch_id)
    selection_rows = db.get_selection(batch_id)
    champion_ids = [r["config_id"] for r in selection_rows]
    for cid in champion_ids:
        fold_acc = [r for r in acc_rows if r["config_id"] == cid and r["fold"] >= 0]
        agg = next(r for r in acc_rows if r["config_id"] == cid and r["fold"] == -1)
        pred_rows = db.get_predictions(batch_id, cid)
        ca = sum(1 for r in pred_rows if r["action_correct"])
        cg = sum(1 for r in pred_rows if r["grade_correct"])
        n = len(pred_rows)
        check(f"{cid} 汇总准确率与 predictions 重算一致",
              abs(ca / n - agg["action_acc"]) < 1e-12 and abs(cg / n - agg["grade_acc"]) < 1e-12,
              f"action={ca}/{n}, grade={cg}/{n}")
        fold_ok = True
        for r in fold_acc:
            fr = [p for p in pred_rows if p["fold"] == r["fold"]]
            fa = sum(1 for p in fr if p["action_correct"]) / len(fr)
            fg = sum(1 for p in fr if p["grade_correct"]) / len(fr)
            if abs(fa - r["action_acc"]) > 1e-12 or abs(fg - r["grade_acc"]) > 1e-12:
                fold_ok = False
        check(f"{cid} 各折准确率与 predictions 重算一致", fold_ok)

    champ_metrics = []
    for r in selection_rows:
        fold_rows = [a for a in acc_rows if a["config_id"] == r["config_id"] and a["fold"] >= 0]
        comb = np.asarray([0.5 * (a["action_acc"] + a["grade_acc"]) for a in fold_rows])
        agg_row = next(a for a in acc_rows if a["config_id"] == r["config_id"] and a["fold"] == -1)
        champ_metrics.append({
            "cid": r["config_id"], "family": r["family"],
            "score": 0.5 * (agg_row["action_acc"] + agg_row["grade_acc"]),
            "std": float(comb.std(ddof=0)),
            "grade": agg_row["grade_acc"],
            "complexity": {"linear": 0, "poly": 1, "rbf": 2}[r["family"]],
        })
    threshold = float(snapshot["pipeline"]["accuracy_tie_threshold"])
    best = max(champ_metrics, key=lambda m: m["score"])
    pool = [m for m in champ_metrics if best["score"] - m["score"] <= threshold + 1e-12]
    pool.sort(key=lambda m: (m["std"], -m["grade"], m["complexity"], m["cid"]))
    expected_winner = pool[0]["cid"]
    check("选核结果符合 准确率+标准差+阈值平局规则",
          batch["selected_config_id"] == expected_winner,
          f"DB={batch['selected_config_id']} 规则重算={expected_winner}")

    print(" [4] 误判清单与重放配置")
    mis = db.get_misclassifications(batch_id, batch["selected_config_id"])
    sel_preds = db.get_predictions(batch_id, batch["selected_config_id"])
    expected_mis = [p for p in sel_preds if not p["grade_correct"] or not p["action_correct"]]
    check("误判清单条数等于所选核预测错误数", len(mis) == len(expected_mis),
          f"mis={len(mis)} pred_errors={len(expected_mis)}")
    check("误判诊断类别合法且分组键非空",
          all(r["diagnosis_category"] in {"intrinsic_structure_hard", "kernel_boundary_shift"}
              and r["grouped_key"] for r in mis))

    cfg_row = db.get_selected_config(batch_id)
    check("选定核外推配置已入库", cfg_row is not None and cfg_row["kernel_params_json"] and cfg_row["transform_stats_json"])
    ref_path = Path(cfg_row["reference_npz_path"])
    if not ref_path.is_absolute():
        ref_path = ROOT / ref_path
    check("重放参考矩阵文件存在", ref_path.exists(), str(ref_path))
    if ref_path.exists():
        rz = np.load(ref_path, allow_pickle=False)
        stats = json.loads(cfg_row["transform_stats_json"])
        rebuilt_ref = rebuild_pca_matrix(data["X"], stats)
        check("全量重放参考 PCA 矩阵可由统计量重建",
              np.max(np.abs(rebuilt_ref - rz["X_ref"])) < 1e-9)
        replay_rows = db.conn.execute(
            "SELECT * FROM replay_checks WHERE batch_id=?", (batch_id,)
        ).fetchall()
        if replay_rows:
            fresh_path = artifact_dir / "data" / f"{batch_id}_replay_fresh.npz"
            check("重放新鲜样本文件存在", fresh_path.exists())
            if fresh_path.exists():
                fz = np.load(fresh_path, allow_pickle=False)
                q_stats = stats
                Xq = rebuild_pca_matrix(fz["X"], q_stats)
                rparams = json.loads(str(rz["kernel_params_json"]))
                Kq = inline_kernel(Xq, rz["X_ref"], str(rz["family"]), rparams)
                ref_ids = [str(v) for v in rz["ref_ids"]]
                ref_grades = np.asarray([str(v) for v in rz["ref_grades"]])
                replay_ok = True
                for i, rr in enumerate(replay_rows):
                    order = topk_order(Kq[i], cfg_row["knn_k"])
                    ids = [ref_ids[int(p)] for p in order]
                    sims = [float(Kq[i, p]) for p in order]
                    if ids != json.loads(rr["neighbor_ids_json"]):
                        replay_ok = False
                    db_sims = json.loads(rr["neighbor_sims_json"])
                    if max(abs(a - b) for a, b in zip(sims, db_sims)) > 1e-9:
                        replay_ok = False
                    scores: dict[str, float] = {}
                    for p in order:
                        g = str(ref_grades[int(p)])
                        scores[g] = scores.get(g, 0.0) + float(Kq[i, p])
                    pred = max(scores, key=lambda g: (scores[g], g))
                    if pred != rr["pred_grade"]:
                        replay_ok = False
                check("重放自检的近邻/相似度/预测可独立复算", replay_ok, f"{len(replay_rows)} 条新鲜样本")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default=str(ROOT / "results" / "biomech_kernels.db"))
    parser.add_argument("--batch", default=None)
    args = parser.parse_args()
    db_path = Path(args.db)
    if not db_path.exists():
        print(f"数据库不存在: {db_path}，请先运行 python3 run_analysis.py")
        return 2
    with AnalysisDB(db_path) as db:
        batches = db.list_batches()
        print(f"数据库 {db_path} 共 {len(batches)} 个批次：")
        for b in batches:
            print(f"  - {b['batch_id']} [{b['dataset_kind']}] selected={b['selected_config_id']}")
        target = [args.batch] if args.batch else [b["batch_id"] for b in batches]
        for bid in target:
            verify_batch(db, bid)
    print(f"\n验收结果：PASS={PASS} FAIL={FAIL}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
