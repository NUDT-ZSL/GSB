#!/usr/bin/env python3
"""按分析批次查询 SQLite 结果，并用选定核配置重放新样本。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ski_biomech.config import ROOT, Config
from ski_biomech.database import AnalysisDB
from ski_biomech.generator import build_synthetic_dataset, generate_biomech
from ski_biomech.replay import load_replay_artifact, score_raw_features


def default_db() -> Path:
    return ROOT / "results" / "biomech_kernels.db"


def print_table(headers: list[str], rows: list[list[object]]) -> None:
    text_rows = [[("" if v is None else str(v)) for v in row] for row in rows]
    widths = [len(h) for h in headers]
    for row in text_rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(cell))
    line = "  ".join(h.ljust(widths[i]) for i, h in enumerate(headers))
    print(line)
    print("  ".join("-" * widths[i] for i in range(len(headers))))
    for row in text_rows:
        print("  ".join(row[i].ljust(widths[i]) for i in range(len(headers))))


def cmd_batches(db: AnalysisDB) -> int:
    rows = db.list_batches()
    print_table(
        ["batch_id", "kind", "samples", "features", "seed", "selected", "created_at"],
        [
            [r["batch_id"], r["dataset_kind"], r["n_samples"], r["n_features"], r["seed"],
             r["selected_config_id"] or "-", r["created_at"]]
            for r in rows
        ],
    )
    print(f"\n共 {len(rows)} 个批次。")
    return 0


def cmd_accuracy(db: AnalysisDB, batch_id: str) -> int:
    batch = db.get_batch(batch_id)
    if batch is None:
        print(f"批次不存在: {batch_id}")
        return 1
    rows = db.get_accuracy(batch_id)
    agg = [r for r in rows if r["fold"] == -1]
    print(f"批次 {batch_id}（{batch['dataset_name']}）汇总准确率：")
    print_table(
        ["config_id", "family", "类别 acc", "档位 acc", "正确类别", "正确档位", "n"],
        [
            [r["config_id"], r["family"], f"{r['action_acc']:.4f}", f"{r['grade_acc']:.4f}",
             r["correct_action"], r["correct_grade"], r["n_val"]]
            for r in sorted(agg, key=lambda r: -(0.5 * (r["action_acc"] + r["grade_acc"])))
        ],
    )
    print("\n各折明细（族冠军配置）：")
    sel = db.get_selection(batch_id)
    champs = [r["config_id"] for r in sel if r["is_family_champion"]]
    fold_rows = [r for r in rows if r["fold"] >= 0 and r["config_id"] in champs]
    print_table(
        ["config_id", "fold", "类别 acc", "档位 acc"],
        [[r["config_id"], r["fold"] + 1, f"{r['action_acc']:.4f}", f"{r['grade_acc']:.4f}"]
         for r in sorted(fold_rows, key=lambda r: (r["config_id"], r["fold"]))],
    )
    print("\n选核记录：")
    print_table(
        ["config_id", "汇总类别", "汇总档位", "综合", "折std", "选中"],
        [
            [r["config_id"], f"{r['pooled_action_acc']:.4f}", f"{r['pooled_grade_acc']:.4f}",
             f"{r['mean_combined']:.4f}", f"{r['std_combined']:.4f}", "★" if r["selected"] else ""]
            for r in sel
        ],
    )
    return 0


def cmd_evidence(db: AnalysisDB, batch_id: str, sample_id: str, config_id: str | None) -> int:
    rows = db.get_evidence(batch_id, sample_id, config_id)
    if not rows:
        print(f"未找到证据：batch={batch_id} sample={sample_id} config={config_id}")
        return 1
    grouped: dict[str, list[sqlite3.Row]] = {}
    for r in rows:
        grouped.setdefault(r["config_id"], []).append(r)
    for cid, group in grouped.items():
        first = group[0]
        print(f"\n== 核配置 {cid}（{first['family']}）查询样本 {first['query_sample_id']} "
              f"真值 {first['query_action']}/{first['query_grade']}，第 {first['fold'] + 1} 折 ==")
        print_table(
            ["rank", "neighbor_id", "similarity", "neighbor_action", "neighbor_grade"],
            [[r["neighbor_rank"], r["neighbor_sample_id"], f"{r['neighbor_similarity']:.10f}",
              r["neighbor_action"], r["neighbor_grade"]] for r in group],
        )
    return 0


def cmd_misclass(db: AnalysisDB, batch_id: str, config_id: str | None, grouped: bool) -> int:
    batch = db.get_batch(batch_id)
    if batch is None:
        print(f"批次不存在: {batch_id}")
        return 1
    if config_id is None:
        config_id = batch["selected_config_id"]
    rows = db.get_misclassifications(batch_id, config_id)
    if not rows:
        print(f"批次 {batch_id} 配置 {config_id} 没有误判记录。")
        return 0
    if grouped:
        groups: dict[str, list] = {}
        for r in rows:
            groups.setdefault(r["grouped_key"], []).append(r)
        print_table(
            ["分组(真实动作/档位)", "误判数", "结构难分", "边界偏移", "样本"],
            [
                [key, len(items),
                 sum(1 for r in items if r["diagnosis_category"] == "intrinsic_structure_hard"),
                 sum(1 for r in items if r["diagnosis_category"] == "kernel_boundary_shift"),
                 ", ".join(r["sample_id"] for r in items)]
                for key, items in sorted(groups.items())
            ],
        )
        return 0
    print_table(
        ["sample_id", "true", "pred", "scope", "diagnosis", "fold"],
        [
            [r["sample_id"], f"{r['true_action']}/{r['true_grade']}",
             f"{r['pred_action']}/{r['pred_grade']}", r["error_scope"],
             "结构难分" if r["diagnosis_category"] == "intrinsic_structure_hard" else "边界偏移",
             r["fold"] + 1]
            for r in rows
        ],
    )
    print(f"\n共 {len(rows)} 条误判；用 `--group` 看分组，或查看报告中的逐条诊断。")
    return 0


def _demo_dataset(batch_row, n: int = 12):
    snapshot = json.loads(batch_row["config_json"])
    dataset_src = snapshot["dataset"]
    kind = batch_row["dataset_kind"]
    seed = int(dataset_src["seed"]) + 7777
    if kind == "biomech":
        cfg = Config.from_dict(dataset_src["config"])
        return generate_biomech(cfg, seed=seed, n_samples=n)
    return build_synthetic_dataset(
        kind,
        seed,
        n_samples=n,
        n_features=int(dataset_src.get("n_features", 8)),
        latent_dim=int(dataset_src.get("latent_dim", 4)),
    )


def cmd_replay(db: AnalysisDB, batch_id: str, demo: bool) -> int:
    batch = db.get_batch(batch_id)
    if batch is None:
        print(f"批次不存在: {batch_id}")
        return 1
    cfg_row = db.get_selected_config(batch_id)
    if cfg_row is None:
        print(f"批次 {batch_id} 缺少选定核配置。")
        return 1
    artifact = load_replay_artifact(db, batch_id)
    print(f"选定核：{artifact.config_id}（{artifact.family}）")
    print(f"核参数：{json.dumps(artifact.params, ensure_ascii=False, sort_keys=True)}")
    print(f"k={artifact.knn_k}，PCA 维数={artifact.transform.n_components}，参考样本={len(artifact.ref_ids)}")
    if not demo:
        spec = json.loads(cfg_row["replay_spec_json"])
        print("\n重放规格：")
        print(json.dumps(spec, ensure_ascii=False, indent=2))
        print("\n用 `--demo` 生成同分布新样本并实际评分。")
        return 0
    fresh = _demo_dataset(batch, n=12)
    preds = score_raw_features(artifact, fresh.X)
    ca = cg = 0
    table_rows = []
    for i, pred in enumerate(preds):
        ta, tg = str(fresh.actions[i]), str(fresh.grades[i])
        ok_a = pred.pred_action == ta
        ok_g = pred.pred_grade == tg
        ca += int(ok_a)
        cg += int(ok_g)
        table_rows.append([
            fresh.sample_ids[i], f"{ta}/{tg}", f"{pred.pred_action}/{pred.pred_grade}",
            "✓" if ok_g else "✗", ", ".join(f"{nid}:{sim:.3f}" for nid, sim in
                                             zip(pred.neighbor_ids[:3], pred.neighbor_sims[:3])),
        ])
    print_table(["新样本", "真值 动作/档位", "预测 动作/档位", "档位", "前3近邻(编号:相似度)"], table_rows)
    print(f"\n重放自检：类别准确率 {ca}/{len(preds)}，档位准确率 {cg}/{len(preds)}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="查询核对比分析批次与重放")
    parser.add_argument("--db", default=str(default_db()))
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("batches")
    p_acc = sub.add_parser("accuracy")
    p_acc.add_argument("batch_id")
    p_ev = sub.add_parser("evidence")
    p_ev.add_argument("batch_id")
    p_ev.add_argument("--sample", required=True)
    p_ev.add_argument("--config", default=None)
    p_mis = sub.add_parser("misclass")
    p_mis.add_argument("batch_id")
    p_mis.add_argument("--config", default=None)
    p_mis.add_argument("--group", action="store_true")
    p_rep = sub.add_parser("replay")
    p_rep.add_argument("batch_id")
    p_rep.add_argument("--demo", action="store_true")
    args = parser.parse_args()

    with AnalysisDB(args.db) as db:
        if args.command == "batches":
            return cmd_batches(db)
        if args.command == "accuracy":
            return cmd_accuracy(db, args.batch_id)
        if args.command == "evidence":
            return cmd_evidence(db, args.batch_id, args.sample, args.config)
        if args.command == "misclass":
            return cmd_misclass(db, args.batch_id, args.config, args.group)
        if args.command == "replay":
            return cmd_replay(db, args.batch_id, args.demo)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
