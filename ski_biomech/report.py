from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from .config import ACTION_CN, GRADE_CN, KERNEL_CN
from .pipeline import RunResult
from .records import SamplePrediction


def pct(value: float) -> str:
    return f"{value * 100:.2f}%"


def cn_action(key: str) -> str:
    return ACTION_CN.get(key, key)


def cn_grade(key: str) -> str:
    return GRADE_CN.get(key, key)


def cn_kernel(family: str) -> str:
    return KERNEL_CN.get(family, family)


def _param_brief(config_id: str, params: dict[str, Any]) -> str:
    family = config_id.split(":", 1)[0]
    if family == "linear":
        return "无参数"
    if family == "poly":
        return f"degree={params.get('degree')}, coef0={params.get('coef0')}, gamma 自适应"
    return f"gamma_scale={params.get('gamma_scale'):g}（实际 gamma={params.get('gamma', float('nan')):.4g}）"


def _accuracy_tables(result: RunResult) -> str:
    lines = ["### 各核每折准确率对照（族内最优参数）", ""]
    lines.append("| 核 | 配置 | 折 | 样本数 | 类别准确率 | 档位准确率 |")
    lines.append("| --- | --- | --- | ---: | ---: | ---: |")
    for family, metric in sorted(result.champions.items()):
        cid = metric.spec.config_id
        for fold in range(len(metric.fold_action_acc)):
            rec = result.metrics[cid]
            n_val = int(round(metric.total_val / len(metric.fold_action_acc)))
            lines.append(
                f"| {cn_kernel(family)} | `{cid}` | 第 {fold + 1} 折 | {n_val} | "
                f"{pct(metric.fold_action_acc[fold])} | {pct(metric.fold_grade_acc[fold])} |"
            )
        lines.append(
            f"| {cn_kernel(family)} | `{cid}` | 汇总(池化) | {metric.total_val} | "
            f"**{pct(metric.pooled_action_acc)}** | **{pct(metric.pooled_grade_acc)}** |"
        )
        lines.append(
            f"| {cn_kernel(family)} | `{cid}` | 均值±标准差 | - | "
            f"{pct(metric.mean_action_acc)}±{pct(metric.std_action_acc)} | "
            f"{pct(metric.mean_grade_acc)}±{pct(metric.std_grade_acc)} |"
        )
    lines.append("")
    lines.append("### 全部参数网格的汇总表现（选参留痕）")
    lines.append("")
    lines.append("| 配置 | 核族 | 参数 | 汇总类别 | 汇总档位 | 综合得分 | 折综合标准差 | 族冠军 |")
    lines.append("| --- | --- | --- | ---: | ---: | ---: | ---: | :---: |")
    champion_ids = {m.spec.config_id for m in result.champions.values()}
    for cid, metric in sorted(result.metrics.items(), key=lambda kv: (-kv[1].pooled_combined, kv[0])):
        lines.append(
            f"| `{cid}` | {cn_kernel(metric.spec.family)} | {_param_brief(cid, metric.spec.params)} | "
            f"{pct(metric.pooled_action_acc)} | {pct(metric.pooled_grade_acc)} | "
            f"{metric.pooled_combined:.4f} | {metric.std_combined:.4f} | "
            f"{'是' if cid in champion_ids else '否'} |"
        )
    lines.append("")
    return "\n".join(lines)


def _neighbor_table(pred: SamplePrediction, sim_digits: int = 4) -> str:
    lines = ["| 近邻排名 | 训练样本编号 | 相似度 | 近邻动作类别 | 近邻档位 |",
             "| ---: | --- | ---: | --- | --- |"]
    for rank, (nid, sim, act, grade) in enumerate(
        zip(pred.neighbor_ids, pred.neighbor_sims, pred.neighbor_actions, pred.neighbor_grades),
        start=1,
    ):
        lines.append(
            f"| {rank} | `{nid}` | {sim:.{sim_digits}f} | {cn_action(act)} | {cn_grade(grade)} |"
        )
    return "\n".join(lines)


def _focus_section(result: RunResult) -> str:
    focus = result.focus
    if focus is None:
        return "### 代表样本判级证据\n\n本批次未找到符合条件的关注样本。\n"
    chosen: SamplePrediction = focus["prediction"]
    comparisons: dict[str, SamplePrediction] = focus["comparisons"]
    focus_title = (
        "教练关注样本：急停动作判级证据"
        if result.dataset.kind == "biomech"
        else "构造对照集代表样本判级证据"
    )
    lines = [
        f"### {focus_title}",
        "",
        f"自动选取的关注样本为 `{chosen.sample_id}`（真值：{cn_action(chosen.true_action)} / "
        f"**{cn_grade(chosen.true_grade)}**；所选核 `{chosen.config_id}` 预测："
        f"{cn_action(chosen.pred_action)} / **{cn_grade(chosen.pred_grade)}**，"
        f"档位{'正确' if chosen.grade_correct else '错误'}）。",
        "",
        "三种核在同一折划分下对该样本的结论对照：",
        "",
        "| 核配置 | 预测档位 | 档位对错 | 档位票数(加权得分) | 预测动作 | 动作对错 |",
        "| --- | --- | :---: | --- | --- | :---: |",
    ]
    for cid, pred in sorted(comparisons.items()):
        votes = ", ".join(f"{cn_grade(k)} {v}" for k, v in sorted(pred.grade_votes.items()))
        weighted = ", ".join(f"{cn_grade(k)} {v:.3f}" for k, v in sorted(pred.grade_weighted.items()))
        lines.append(
            f"| `{cid}` | {cn_grade(pred.pred_grade)} | "
            f"{'✅' if pred.grade_correct else '❌'} | {votes}；加权 {weighted} | "
            f"{cn_action(pred.pred_action)} | {'✅' if pred.action_correct else '❌'} |"
        )
    lines.extend(
        [
            "",
            f"所选核 `{chosen.config_id}` 下参与判级的 top-{len(chosen.neighbor_ids)} 近邻（按核相似度降序）：",
            "",
            _neighbor_table(chosen),
            "",
            "**判级解释**：",
            f"- 该样本的近邻档位分布为 "
            + "、".join(
                f"{cn_grade(k)} {v} 个" for k, v in sorted(distribution_of(chosen.neighbor_grades).items())
            )
            + "；判级采用相似度加权投票，各类得分=该类近邻相似度之和，取最高分档位（票数分布仅作解释）；",
            f"- 近邻相似度可由 `results/artifacts/matrices/{result.batch_id}/` 中对应折的 "
            "`fold_<k>.npz` 样本矩阵与核参数独立重算（验收脚本会逐行核对）；",
            "- 若线性核与所选核结论不同，差异来自两种核的相似度几何：线性核只度量 PCA 空间内积方向，"
            "RBF 度量局部欧氏距离，多项式核引入二次/三次特征交互。",
            "",
        ]
    )
    lin_pred = comparisons.get("linear:default")
    if lin_pred is not None and lin_pred.config_id != chosen.config_id:
        lines.extend(
            [
                f"**线性核 `linear:default` 对同一关注样本的 top-{len(lin_pred.neighbor_ids)} 近邻对照**：",
                "",
                _neighbor_table(lin_pred),
                "",
            ]
        )
    return "\n".join(lines)


def _disagreement_section(result: RunResult) -> str:
    preds = result.champion_preds
    config_ids = list(preds.keys())
    maps = {cid: {p.sample_id: p for p in ps} for cid, ps in preds.items()}
    winner_cid = result.selection.winner_config_id
    disagreements = []
    for sid, winner_pred in maps[winner_cid].items():
        grade_by_cid = {cid: maps[cid][sid].pred_grade for cid in config_ids}
        if len(set(grade_by_cid.values())) > 1:
            disagreements.append((sid, winner_pred, grade_by_cid))
    lines = [
        "### 跨核档位分歧样本索引",
        "",
        f"三种核族冠军配置在同一折划分下对 {len(disagreements)} 个验证样本给出了不同档位结论"
        "（完整逐近邻证据见数据库 `neighbor_evidence` 表与 CSV）：",
        "",
    ]
    if not disagreements:
        lines.append("本批次三种核的档位结论完全一致。")
        lines.append("")
        return "\n".join(lines)

    def sort_key(item: tuple[str, SamplePrediction, dict[str, str]]) -> tuple[int, int, str]:
        sid, winner_pred, grade_by_cid = item
        is_estop = int(winner_pred.true_action == "emergency_stop")
        selected_vs_linear = int(grade_by_cid.get("linear:default") != grade_by_cid[winner_cid])
        return (-is_estop, -selected_vs_linear, sid)

    disagreements.sort(key=sort_key)
    lines.append("| 样本 | 真值 动作/档位 | 选定核结论 | 线性核 | 多项式核 | RBF 核 |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for sid, winner_pred, grade_by_cid in disagreements[:15]:
        def cell(cid: str) -> str:
            pred = maps[cid][sid]
            mark = "✓" if pred.grade_correct else "✗"
            return f"{cn_grade(grade_by_cid[cid])}({mark})"
        lines.append(
            f"| `{sid}` | {cn_action(winner_pred.true_action)}/{cn_grade(winner_pred.true_grade)} | "
            f"`{winner_cid}`→{cell(winner_cid)} | {cell('linear:default')} | "
            f"{cell(result.champions['poly'].spec.config_id)} | {cell(result.champions['rbf'].spec.config_id)} |"
        )
    lines.append("")
    lines.append(
        "查看任意样本的逐近邻证据：`python query_db.py evidence "
        f"{result.batch_id} --sample <样本编号>`；误判根因见下一节。"
    )
    lines.append("")
    return "\n".join(lines)


def distribution_of(labels: list[str]) -> dict[str, int]:
    dist: dict[str, int] = {}
    for label in labels:
        dist[label] = dist.get(label, 0) + 1
    return dist


def _misclass_section(result: RunResult) -> str:
    winner_cid = result.selection.winner_config_id
    lines = ["### 误判清单与根因分析", ""]
    counts: dict[str, dict[str, int]] = {}
    for row in result.misclass_rows:
        cid = row["config_id"]
        bucket = counts.setdefault(cid, {"grade": 0, "action": 0, "both": 0, "total": 0})
        bucket[row["error_scope"]] = bucket.get(row["error_scope"], 0) + 1
        bucket["total"] += 1
    lines.append("各核冠军配置的误判数量（同一验证样本在不同核下分别记录）：")
    lines.append("")
    lines.append("| 核配置 | 仅档位错 | 仅动作错 | 两者皆错 | 误判总数 |")
    lines.append("| --- | ---: | ---: | ---: | ---: |")
    for cid in sorted(counts):
        b = counts[cid]
        lines.append(f"| `{cid}` | {b['grade']} | {b['action']} | {b['both']} | {b['total']} |")
    lines.append("")

    selected_rows = [r for r in result.misclass_rows if r["config_id"] == winner_cid]
    lines.append(f"#### 所选核 `{winner_cid}` 的误判按动作类别×档位分组")
    lines.append("")
    group: dict[str, list[dict[str, Any]]] = {}
    for row in selected_rows:
        key = f"{cn_action(row['true_action'])} / {cn_grade(row['true_grade'])}"
        group.setdefault(key, []).append(row)
    if not selected_rows:
        lines.append("所选核在全部验证样本上动作与档位均判别正确，无误判记录。")
        lines.append("")
        return "\n".join(lines)
    lines.append("| 分组（真实动作/真实档位） | 误判数 | 其中数据结构难分 | 其中核边界偏移 | 涉及样本 |")
    lines.append("| --- | ---: | ---: | ---: | --- |")
    for key in sorted(group):
        rows = group[key]
        n_hard = sum(1 for r in rows if r["diagnosis_category"] == "intrinsic_structure_hard")
        n_shift = sum(1 for r in rows if r["diagnosis_category"] == "kernel_boundary_shift")
        ids = ", ".join(f"`{r['sample_id']}`" for r in rows)
        lines.append(f"| {key} | {len(rows)} | {n_hard} | {n_shift} | {ids} |")
    lines.append("")
    lines.append("#### 逐样本误判明细（含近邻构成与诊断）")
    lines.append("")
    for row in sorted(selected_rows, key=lambda r: (r["grouped_key"], r["sample_id"])):
        category_cn = (
            "数据结构本身难分"
            if row["diagnosis_category"] == "intrinsic_structure_hard"
            else "核选择导致边界偏移"
        )
        lines.append(
            f"**{row['sample_id']}** — 真值 {cn_action(row['true_action'])} / "
            f"{cn_grade(row['true_grade'])}；所选核预测 {cn_action(row['pred_action'])} / "
            f"{cn_grade(row['pred_grade'])}；诊断：**{category_cn}**（第 {row['fold'] + 1} 折）"
        )
        lines.append("")
        pred = _pred_from_row(row)
        lines.append(_neighbor_table(pred))
        lines.append("")
        lines.append(f"- 近邻档位分布：{_dist_text(row['neighbor_grade_dist'])}；"
                     f"近邻动作分布：{_dist_text(row['neighbor_action_dist'])}")
        if row.get("euclidean_grade_dist"):
            lines.append(f"- 核无关欧氏 top-{sum(row['euclidean_grade_dist'].values())} 邻域档位分布："
                         f"{_dist_text(row['euclidean_grade_dist'])}")
        consensus_bits = []
        for cid, info in sorted(row["kernel_consensus"].items()):
            ok = info["grade_correct"] if row["error_scope"] in ("grade", "both") else info["action_correct"]
            label = info["pred_grade"] if row["error_scope"] in ("grade", "both") else info["pred_action"]
            consensus_bits.append(f"{info['kernel_cn']}→{cn_grade(label) if row['error_scope'] in ('grade','both') else cn_action(label)}{'✓' if ok else '✗'}")
        lines.append(f"- 跨核共识：{'；'.join(consensus_bits)}")
        lines.append(f"- 诊断说明：{row['diagnosis_detail']}")
        lines.append("")
    return "\n".join(lines)


def _pred_from_row(row: dict[str, Any]) -> SamplePrediction:
    return SamplePrediction(
        batch_id=row["batch_id"],
        fold=row["fold"],
        config_id=row["config_id"],
        family=row["family"],
        sample_id=row["sample_id"],
        row_index=row["row_index"],
        true_action=row["true_action"],
        true_grade=row["true_grade"],
        pred_action=row["pred_action"],
        pred_grade=row["pred_grade"],
        neighbor_ids=row["neighbor_ids"],
        neighbor_sims=row["neighbor_sims"],
        neighbor_actions=row["neighbor_actions"],
        neighbor_grades=row["neighbor_grades"],
    )


def _dist_text(dist: dict[str, int]) -> str:
    return "、".join(f"{cn_grade(k) if k in GRADE_CN else cn_action(k)} {v} 个" for k, v in sorted(dist.items()))


def _selection_section(result: RunResult) -> str:
    sel = result.selection
    lines = [
        "### 选核规则与结果",
        "",
        "选核同时使用汇总准确率与各折准确率标准差：先在每个核族内按汇总综合准确率"
        "（动作类别与档位准确率的算术均值）选参数冠军，折间标准差作为稳定性次级排序；"
        f"若两个核汇总综合准确率差距小于阈值 δ={sel.tie_threshold:.3f}，则在决胜池中优先选择折间标准差更小者，"
        "仍相同则依次比较档位汇总准确率与核复杂度（线性<多项式<RBF）。",
        "",
        "```text",
        sel.reason,
        "```",
        "",
        "### 所选核外推评分配置（教练可重放）",
        "",
        f"- 批次 ID：`{result.batch_id}`",
        f"- 选定配置：`{sel.winner_config_id}`（{cn_kernel(sel.winner_family)}）",
        f"- 核参数：`{sel.winner.spec.params}`；折内实际 gamma 按各训练折尺度解析并保存在 `fold_*.npz`",
        f"- 近邻数 k：`{result.config_snapshot['pipeline']['knn_k']}`（top-k 相似度降序多数投票，平票按相似度和裁决）",
        f"- PCA 维数：`{result.config_snapshot['pipeline']['pca_components']}`（StandardScaler + PCA，"
        "CV 中统计量仅由训练折估计；外推配置在全量样本上重拟合）",
        f"- 重放参考矩阵与统计量：`{result.paths['reference_npz']}`",
        f"- 原始样本矩阵：`{result.paths['samples_npz']}`",
        "- 重放命令：`python query_db.py replay " + result.batch_id + " --demo`",
        "",
    ]
    if result.replay_summary.get("ran"):
        rs = result.replay_summary
        lines.extend(
            [
                f"已用固定种子 {rs['seed']} 新生成 {rs['n']} 个同分布样本做外推重放自检："
                f"类别准确率 {pct(rs['action_acc'])}（{rs['correct_action']}/{rs['n']}），"
                f"档位准确率 {pct(rs['grade_acc'])}（{rs['correct_grade']}/{rs['n']}）。",
                "",
            ]
        )
    return "\n".join(lines)


def write_batch_report(result: RunResult, report_dir: Path) -> Path:
    report_dir.mkdir(parents=True, exist_ok=True)
    csv_dir = report_dir / "csv"
    csv_dir.mkdir(parents=True, exist_ok=True)
    path = report_dir / f"{result.batch_id}_report.md"
    dataset = result.dataset
    lines = [
        f"# 核对比分析批次报告：{dataset.name}",
        "",
        f"- 批次 ID：`{result.batch_id}`",
        f"- 生成时间（UTC）：{result.created_at}",
        f"- 数据类型：`{dataset.kind}`；固定种子：`{dataset.seed}`",
        f"- 样本数：{dataset.n_samples}；特征维数：{dataset.n_features}",
        f"- 交叉验证：{result.config_snapshot['pipeline']['cv_splits']} 折分层 "
        "（分层键=动作类别×档位，三种核共用同一划分）",
        f"- 近邻数 k：{result.config_snapshot['pipeline']['knn_k']}；"
        f"PCA 目标维数：{result.config_snapshot['pipeline']['pca_components']}",
        f"- SQLite 数据库：`results/biomech_kernels.db`（批次记录追加写入，不覆盖历史批次）",
        "",
        "## 1. 数据与真值",
        "",
        f"生成器内嵌每个样本的动作类别、档位真值与来源配置（见 `samples` 表与 "
        f"`{result.paths['samples_npz'].name}`）。动作分布与档位分布由配置 `action_proportions`、"
        "`grade_proportion` 控制；主数据包含关节角度时序块、测力台核心特征与台体通道块。",
        "",
        "## 2. 折内防泄漏变换",
        "",
        "每一折仅用训练折拟合 `StandardScaler` 与 `PCA`（`svd_solver='full'`，确定性 SVD），"
        "验证折只调用已拟合变换投影；各折统计量与 PCA 载荷保存在 "
        f"`{result.paths['matrix_dir']}/fold_<k>.npz`，"
        "验收脚本可从原始特征与统计量重建 PCA 矩阵并逐值核对。",
        "",
        "## 3. 核相似度与判别",
        "",
        "对每组核参数计算训练折内部相似度矩阵与验证折→训练折相似度矩阵；"
        "验证样本按核相似度稳定降序取 top-k 训练样本，以核相似度加权投票"
        "（类别得分=同类近邻相似度之和）给出动作类别与档位；"
        "相似度量纲按训练折尺度自适应（RBF gamma 取 `gamma_scale/中位成对平方距离`，"
        "多项式 gamma 取 `1/中位|内积|`），保证参数网格跨折可比。",
        "",
        _accuracy_tables(result),
        _selection_section(result),
        _focus_section(result),
        _disagreement_section(result),
        _misclass_section(result),
        "## 7. 数据产物与查询",
        "",
        f"- 本报告：`{path}`",
        f"- 样本矩阵：`{result.paths['samples_npz']}`",
        f"- 折矩阵与核矩阵：`{result.paths['matrix_dir']}/fold_0.npz` …",
        f"- 选定核重放参考：`{result.paths['reference_npz']}`",
        "- 批次查询：`python query_db.py batches` / `python query_db.py accuracy "
        f"{result.batch_id}` / `python query_db.py evidence {result.batch_id} --sample <样本编号>`",
        "- 验收复核：`python verify_acceptance.py`",
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")
    _export_csvs(result, csv_dir)
    return path


def _export_csvs(result: RunResult, csv_dir: Path) -> None:
    acc_path = csv_dir / f"{result.batch_id}_accuracy_grid.csv"
    with acc_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(["config_id", "family", "fold", "n_val", "action_acc", "grade_acc"])
        for row in result.accuracy_db_rows:
            writer.writerow([
                row["config_id"], row["family"], row["fold"], row["n_val"],
                f"{row['action_acc']:.6f}", f"{row['grade_acc']:.6f}",
            ])
    winner_cid = result.selection.winner_config_id
    ev_path = csv_dir / f"{result.batch_id}_evidence_{winner_cid.replace(':', '_')}.csv"
    with ev_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(["query_sample_id", "fold", "rank", "neighbor_sample_id",
                         "neighbor_similarity", "neighbor_action", "neighbor_grade"])
        for pred in result.champion_preds.get(winner_cid, []):
            for rank, (nid, sim, act, grade) in enumerate(
                zip(pred.neighbor_ids, pred.neighbor_sims, pred.neighbor_actions, pred.neighbor_grades), 1
            ):
                writer.writerow([pred.sample_id, pred.fold, rank, nid, f"{sim:.10f}", act, grade])
    mis_path = csv_dir / f"{result.batch_id}_misclass_{winner_cid.replace(':', '_')}.csv"
    with mis_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(["sample_id", "true_action", "true_grade", "pred_action", "pred_grade",
                         "error_scope", "diagnosis_category", "grouped_key", "neighbor_ids",
                         "neighbor_sims", "neighbor_grade_dist", "diagnosis_detail"])
        for row in [r for r in result.misclass_rows if r["config_id"] == winner_cid]:
            writer.writerow([
                row["sample_id"], row["true_action"], row["true_grade"], row["pred_action"],
                row["pred_grade"], row["error_scope"], row["diagnosis_category"], row["grouped_key"],
                "|".join(row["neighbor_ids"]),
                "|".join(f"{v:.6f}" for v in row["neighbor_sims"]),
                str(row["neighbor_grade_dist"]), row["diagnosis_detail"],
            ])


def write_run_report(results: list[RunResult], report_dir: Path, db_path: Path) -> Path:
    report_dir.mkdir(parents=True, exist_ok=True)
    path = report_dir / "kernel_comparison_report.md"
    main = next((r for r in results if r.dataset.kind == "biomech"), results[0])
    lines = [
        "# 滑雪动作核相似度对比分析 · 总报告",
        "",
        f"本次运行共生成 {len(results)} 个分析批次，全部写入 SQLite：`{db_path}`；"
        "各批次记录独立追加，修改配置后重跑会生成新批次，历史划分与选核记录不被覆盖。",
        "",
        "## 一、执行摘要（给教练的结论）",
        "",
        f"- 主数据（{main.dataset.name}）共 {main.dataset.n_samples} 个样本、"
        f"{main.dataset.n_features} 维特征，{main.config_snapshot['pipeline']['cv_splits']} 折统一分层交叉验证。",
        f"- 客观选核结果：**{cn_kernel(main.selection.winner_family)} "
        f"`{main.selection.winner_config_id}`**；汇总类别准确率 "
        f"{pct(main.selection.winner.pooled_action_acc)}，汇总档位准确率 "
        f"{pct(main.selection.winner.pooled_grade_acc)}，折间综合标准差 "
        f"{main.selection.winner.std_combined:.4f}。",
        f"- 教练追问的急停关注样本见主批次报告 `{main.batch_id}_report.md` 的「教练关注样本证据」一节，"
        "其中列出了把该急停动作判为需改进的全部近邻编号、相似度与档位标签。",
        f"- 误判清单按动作类别×档位分组并区分根因（数据结构难分 / 核边界偏移），"
        f"见 `{main.batch_id}_report.md`。",
        f"- 线性可分与强非线性两组构造对照的选核敏感性结论见下文第四节。",
        "- 验收：运行 `python verify_acceptance.py` 可独立核对准确率、选核规则与逐近邻相似度重算。",
        "",
        "## 二、批次总览",
        "",
        "| 批次 | 数据类型 | 样本/维度 | 选定核配置 | 类别准确率 | 档位准确率 | 折标准差 |",
        "| --- | --- | --- | --- | ---: | ---: | ---: |",
    ]
    for result in results:
        w = result.selection.winner
        lines.append(
            f"| `{result.batch_id}` | {result.dataset.name} | "
            f"{result.dataset.n_samples}/{result.dataset.n_features} | "
            f"{cn_kernel(w.spec.family)} `{w.spec.config_id}` | "
            f"{pct(w.pooled_action_acc)} | {pct(w.pooled_grade_acc)} | {w.std_combined:.4f} |"
        )
    lines.append("")
    lines.append("## 三、主数据核对比结论")
    lines.append("")
    lines.append(main.selection.reason)
    lines.append("")
    main_mis = [r for r in main.misclass_rows if r["config_id"] == main.selection.winner_config_id]
    n_hard = sum(1 for r in main_mis if r["diagnosis_category"] == "intrinsic_structure_hard")
    n_shift = sum(1 for r in main_mis if r["diagnosis_category"] == "kernel_boundary_shift")
    lines.extend(
        [
            f"所选核在主数据验证集上共 {len(main_mis)} 个误判样本："
            f"其中 {n_hard} 个诊断为数据结构本身难分（三核共识错误或欧氏邻域混杂），"
            f"{n_shift} 个诊断为核选择导致边界偏移（其他核能正确判别）。"
            "完整逐样本近邻构成与解释见主批次报告。",
            "",
            "## 四、数据结构敏感性对照（要求 7）",
            "",
        ]
    )
    linear_ds = next((r for r in results if r.dataset.kind == "linear_separable"), None)
    nonlinear_ds = next((r for r in results if r.dataset.kind == "nonlinear"), None)
    if linear_ds and nonlinear_ds:
        lw = linear_ds.selection.winner
        nw = nonlinear_ds.selection.winner
        lines.extend(
            [
                "两组人工构造样本走完全相同的标准化→折内 PCA→统一分层 CV→多核网格→选核流程：",
                "",
                f"- 线性可分集（grade 由线性超平面生成，动作类别为三个线性簇）：选定 "
                f"**{cn_kernel(lw.spec.family)} `{lw.spec.config_id}`**，"
                f"档位准确率 {pct(lw.pooled_grade_acc)}（标准差 {lw.std_grade_acc:.4f}）。",
                f"- 强非线性集（grade 由同心双环生成，线性核理论上无法划分内外环）：选定 "
                f"**{cn_kernel(nw.spec.family)} `{nw.spec.config_id}`**，"
                f"档位准确率 {pct(nw.pooled_grade_acc)}；其中线性核在该集档位准确率仅 "
                f"{pct(nonlinear_ds.metrics['linear:default'].pooled_grade_acc)}。",
                "",
            ]
        )
        same = lw.spec.family == nw.spec.family and lw.spec.config_id == nw.spec.config_id
        same_family = lw.spec.family == nw.spec.family
        if not same and not same_family:
            lines.append(
                "**敏感性结论：两组构造数据的选核结果随数据结构改变而改变**——线性结构上"
                f"{cn_kernel(lw.spec.family)}凭借归纳偏置与稳定性胜出，强非线性环形结构上"
                f"{cn_kernel(nw.spec.family)}的局部相似度几何明显占优。说明本核对比流程对数据结构敏感，"
                "并非固定输出某一种核。"
            )
        elif same_family and not same:
            lines.append(
                f"**敏感性结论：两组构造数据均选中 {cn_kernel(lw.spec.family)} 族，但参数不同**"
                f"（线性集 `{lw.spec.config_id}` vs 非线性集 `{nw.spec.config_id}`），"
                "参数尺度随结构自适应；若需更严格的族级分化，可扩大 gamma/degree 网格或提高构造非线性强度。"
            )
        else:
            lines.append(
                f"**注意：两组构造样本给出了相同的选核结论（`{lw.spec.config_id}`）。** "
                "原因是 kernel-kNN 投票对核的差异具有一定鲁棒性，且参数网格中的宽尺度 RBF/多项式"
                "可近似线性判别、紧尺度 RBF 也能处理线性边界；选核规则在准确率差距小于阈值时还会"
                "优先稳定性与简单核。该结果本身说明：在当前样本量与网格下流程未表现出族级敏感性，"
                "但每折准确率与近邻证据仍显示核间边界差异（见各批次报告），不应据此认为核选择无关紧要。"
            )
        lines.append("")
        lines.append("### 对照批次关键指标")
        lines.append("")
        lines.append("| 构造集 | 线性核档位 acc | 多项式冠军档位 acc | RBF 冠军档位 acc | 选定 |")
        lines.append("| --- | ---: | ---: | ---: | --- |")
        for ds in (linear_ds, nonlinear_ds):
            lin = ds.metrics["linear:default"].pooled_grade_acc
            poly_cid = ds.champions.get("poly").spec.config_id
            rbf_cid = ds.champions.get("rbf").spec.config_id
            lines.append(
                f"| {ds.dataset.name} | {pct(lin)} | {pct(ds.metrics[poly_cid].pooled_grade_acc)} | "
                f"{pct(ds.metrics[rbf_cid].pooled_grade_acc)} | `{ds.selection.winner_config_id}` |"
            )
        lines.append("")
    lines.extend(
        [
            "## 五、复现与查询",
            "",
            "```bash",
            "python3 run_analysis.py                      # 用 config.json 固定种子跑全部三个数据集",
            "python3 run_analysis.py --set n_samples=480  # 改配置重跑，生成新批次，不覆盖旧批次",
            "python3 query_db.py batches                  # 查看所有分析批次",
            "python3 query_db.py accuracy <batch_id>      # 查看核准确率对照",
            "python3 query_db.py evidence <batch_id> --sample BIO-00012",
            "python3 query_db.py misclass <batch_id>     # 查看误判清单",
            "python3 query_db.py replay <batch_id> --demo # 用选定核配置重放新样本",
            "python3 verify_acceptance.py                 # 独立验收核对",
            "```",
            "",
            f"各批次完整报告：`{report_dir}/<batch_id>_report.md`；CSV 明细：`{report_dir}/csv/`。",
            "",
        ]
    )
    path.write_text("\n".join(lines), encoding="utf-8")
    return path
