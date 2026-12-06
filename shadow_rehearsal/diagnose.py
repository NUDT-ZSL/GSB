"""姿态与声誉传播诊断视图（业务要求 8）。

- 读取已生成的轮廓图 ``shadow_contour.png`` 与 ``reputation_series.json``、
  ``posture_verdict.json`` 等产物；
- 在轮廓图上叠加灯幕区域网格、全部关节点、越限关节的钳制位置（红圈）
  与未钳制位置（橙叉），并标注关节编号与有符号越界量；
- 右侧绘制各圈层逐轮声誉/信任曲线；
- 生成 ``diagnostic_report.md``：越限清单、连通性诊断、逐轮声誉/信任/
  传播来源、路径贡献台账、档位裁决与增量核对结果。

PNG 内文字使用关节/圈层编号（系统无中文字体），中文说明全部在 Markdown
报告与控制台输出中。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

from .projection import ScreenProjector
from .reportio import write_json


def render_diagnostic_view(
    output_dir: str | Path,
    sample: dict[str, Any],
    posture_report: dict[str, Any],
    reputation_result: dict[str, Any],
    contour_image_path: str | Path,
    out_path: str | Path | None = None,
    diff_report: dict[str, Any] | None = None,
    contour_diagnostics: dict[str, Any] | None = None,
) -> Path:
    output_dir = Path(output_dir)
    out_path = Path(out_path) if out_path else output_dir / "diagnostic_view.png"
    projector = ScreenProjector(sample["screen"])

    contour_array = np.asarray(Image.open(contour_image_path).convert("L"))

    fig = plt.figure(figsize=(18, 9.5), dpi=120)
    grid_spec = fig.add_gridspec(
        2, 2, width_ratios=[1.35, 1.0], height_ratios=[1.0, 1.0],
        wspace=0.22, hspace=0.32, left=0.04, right=0.97, top=0.92, bottom=0.07,
    )
    ax_image = fig.add_subplot(grid_spec[:, 0])
    ax_rep = fig.add_subplot(grid_spec[0, 1])
    ax_trust = fig.add_subplot(grid_spec[1, 1])

    ax_image.imshow(contour_array, cmap="gray", origin="upper", interpolation="nearest")
    if diff_report and diff_report.get("diff_pixels_xy"):
        diff_pixels = np.asarray(diff_report["diff_pixels_xy"], dtype=float)
        ax_image.scatter(
            diff_pixels[:, 0], diff_pixels[:, 1], s=7, c="#ffd400",
            marker="s", alpha=0.55, zorder=4, linewidths=0,
            label=f"clamped-vs-raw diff ({len(diff_pixels)})",
        )
    if contour_diagnostics:
        for break_item in contour_diagnostics.get("breaks", []):
            pa = break_item["pixel_a_xy"]
            pb = break_item["pixel_b_xy"]
            ax_image.plot(
                [pa[0], pb[0]], [pa[1], pb[1]],
                color="#9467bd", lw=1.6, ls=":", zorder=9,
            )
            ax_image.scatter(
                [pa[0], pb[0]], [pa[1], pb[1]], s=160, marker="P",
                facecolors="none", edgecolors="#9467bd", linewidths=2.0, zorder=10,
                label=f"break {break_item['break_id']} gap={break_item['gap_width_px']}px",
            )
    width = projector.width_px
    height = projector.height_px
    for col in range(1, projector.region_cols):
        x = col * width / projector.region_cols
        ax_image.axvline(x=x, color="#1f77b4", lw=0.9, ls="--", alpha=0.75, zorder=3)
    for row in range(1, projector.region_rows):
        y = row * height / projector.region_rows
        ax_image.axhline(y=y, color="#1f77b4", lw=0.9, ls="--", alpha=0.75, zorder=3)
    for bounds in projector.region_bounds_pixels():
        short_id = bounds["region_id"].replace(projector.region_prefix + "-", "")
        cx, cy = bounds["center_px"]
        ax_image.text(
            cx, cy, short_id, color="#1f77b4", fontsize=9, alpha=0.85,
            ha="center", va="center", zorder=4,
            bbox=dict(boxstyle="round,pad=0.15", fc="white", ec="none", alpha=0.6),
        )

    for joint in posture_report.get("joints", []):
        pixel = joint.get("pixel_xy")
        if pixel:
            ax_image.scatter(
                pixel[0], pixel[1], s=14, c="#2ca02c", marker="o",
                alpha=0.7, zorder=5, edgecolors="white", linewidths=0.4,
            )

    for item in posture_report.get("overflow", []):
        clamped_pixel = item.get("pixel_xy")
        raw_pixel = item.get("unclamped_pixel_xy")
        if raw_pixel:
            ax_image.scatter(
                raw_pixel[0], raw_pixel[1], s=130, marker="x",
                c="#ff7f0e", linewidths=2.2, zorder=6,
            )
        if clamped_pixel:
            ax_image.scatter(
                clamped_pixel[0], clamped_pixel[1], s=300, marker="o",
                facecolors="none", edgecolors="#d62728", linewidths=2.4, zorder=7,
            )
            direction_tag = "OVER+" if item["direction"] == "above_upper" else "UNDER-"
            label = f"{item['joint_id']} {direction_tag} {item['overflow_signed_deg']:+.1f}d"
            offset_map = {
                "J_F2_R": (18, -34),
                "J_F3_R": (-12, 20),
                "J_ANK_R": (14, 18),
            }
            text_offset = offset_map.get(item["joint_id"], (10, -14))
            ax_image.annotate(
                label,
                xy=(clamped_pixel[0], clamped_pixel[1]),
                xytext=text_offset,
                textcoords="offset points",
                fontsize=10, fontweight="bold", color="#d62728",
                zorder=8,
                bbox=dict(boxstyle="round,pad=0.25", fc="white", ec="#d62728", alpha=0.9),
                arrowprops=dict(arrowstyle="->", color="#d62728", lw=1.2),
            )

    ax_image.set_xlim(-0.5, width - 0.5)
    ax_image.set_ylim(height - 0.5, -0.5)
    if diff_report and diff_report.get("diff_pixels_xy"):
        ax_image.legend(loc="upper right", fontsize=8, framealpha=0.85)
    ax_image.set_title(
        "Shadow contour (clamped) with over-limit joints\n"
        "red ring = over-limit joint | orange x = unclamped pivot | "
        "yellow squares = clamped/raw diff | blue grid = regions",
        fontsize=12,
    )
    ax_image.set_xlabel("pixel col (x)")
    ax_image.set_ylabel("pixel row (y, down)")

    order = reputation_result["circle_order"]
    rounds = reputation_result["rounds"]
    round_axis = list(range(rounds + 1))
    colors = plt.cm.tab10.colors
    for index, cid in enumerate(order):
        rep_series = [
            reputation_result["series"][cid][k]["reputation"] for k in round_axis
        ]
        trust_series = [
            reputation_result["series"][cid][k]["trust"] for k in round_axis
        ]
        color = colors[index % len(colors)]
        ax_rep.plot(
            round_axis, rep_series, marker="o", ms=4, lw=1.8,
            color=color, label=cid,
        )
        ax_trust.plot(
            round_axis, trust_series, marker="s", ms=4, lw=1.8,
            color=color, label=cid,
        )
    ax_rep.set_title("Reputation score by round", fontsize=12)
    ax_rep.set_xlabel("propagation round")
    ax_rep.set_ylabel("reputation")
    ax_rep.grid(alpha=0.3)
    ax_rep.legend(ncol=3, fontsize=8, loc="best")
    ax_trust.set_title("Trust evolution by round", fontsize=12)
    ax_trust.set_xlabel("propagation round")
    ax_trust.set_ylabel("trust")
    ax_trust.set_ylim(0.0, 1.05)
    ax_trust.grid(alpha=0.3)
    ax_trust.legend(ncol=3, fontsize=8, loc="best")

    fig.suptitle(
        f"Shadow Puppet Rehearsal Diagnostic View (seed={sample.get('seed')})",
        fontsize=15, fontweight="bold",
    )
    fig.savefig(out_path, dpi=120)
    plt.close(fig)
    return out_path


def _md_table(headers: list[str], rows: list[list[Any]]) -> str:
    lines = ["| " + " | ".join(headers) + " |",
             "| " + " | ".join(["---"] * len(headers)) + " |"]
    for row in rows:
        cells = []
        for cell in row:
            text = str(cell)
            text = text.replace("|", "\\|").replace("\n", " ")
            cells.append(text)
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def write_diagnostic_report_md(
    output_dir: str | Path,
    sample: dict[str, Any],
    bone_summary: dict[str, Any],
    posture_report: dict[str, Any],
    contour_diagnostics: dict[str, Any],
    diff_report: dict[str, Any],
    diff_regions: dict[str, int],
    reputation_result: dict[str, Any],
    verdicts: list[dict[str, Any]],
    incremental_report: dict[str, Any] | None,
    out_path: str | Path | None = None,
) -> Path:
    output_dir = Path(output_dir)
    out_path = Path(out_path) if out_path else output_dir / "diagnostic_report.md"
    circle_names = {c["id"]: c["name"] for c in sample["circles"]}
    lines: list[str] = []
    lines.append("# 皮影数字彩排诊断报告")
    lines.append("")
    lines.append(f"- 固定种子：`{sample.get('seed')}`；样本版本：`{sample.get('schema_version')}`")
    lines.append(f"- 关节数：{bone_summary['joint_count']}；根关节：`{bone_summary['root_joint_id']}`")
    lines.append(f"- 传播轮数：{reputation_result['rounds']}；衰减系数：{reputation_result['parameters']['decay']}")
    lines.append("")

    lines.append("## 1. 骨骼结构摘要")
    lines.append("")
    rows = []
    for joint in bone_summary["joints"]:
        rows.append([
            joint["joint_id"], joint["joint_name"],
            joint["parent_id"] if joint["parent_id"] else "—（根）",
            joint["depth"],
            f"[{joint['limit_min_deg']:g}, {joint['limit_max_deg']:g}]",
            f"{joint['angle_input_deg']:g}",
        ])
    lines.append(_md_table(
        ["关节编号", "名称", "父编号", "层深", "限位区间(度)", "输入角(度)"], rows
    ))
    lines.append("")

    lines.append("## 2. 越限关节裁决清单")
    lines.append("")
    if posture_report["overflow"]:
        rows = []
        direction_cn = {
            "above_upper": "越上界 ↑",
            "below_lower": "越下界 ↓",
            "within_limit": "未越限",
        }
        for item in posture_report["overflow"]:
            rows.append([
                item["joint_id"], item["joint_name"],
                direction_cn.get(item["direction"], item["direction"]),
                f"{item['angle_input_deg']:.4f}",
                f"{item['angle_clamped_deg']:.4f}",
                f"{item['overflow_signed_deg']:+.4f}",
                f"{item['overflow_abs_deg']:.4f}",
                item.get("region_id") or "—",
                f"({item['pixel_xy'][0]:.1f},{item['pixel_xy'][1]:.1f})"
                if item.get("pixel_xy") else "—",
            ])
        lines.append(_md_table(
            ["关节编号", "名称", "越界方向", "输入角", "钳制角",
             "有符号越界量(输入-钳制)", "越界绝对量", "灯幕区域", "像素坐标"],
            rows,
        ))
    else:
        lines.append("本样本无越限关节。")
    lines.append("")
    lines.append(
        "> 约定：`overflow_signed = angle_input - angle_clamped`；"
        "正值表示越过限位上界，负值表示跌破下界；未越限关节该值为 0。"
    )
    lines.append("")

    lines.append("## 3. 影子轮廓连通性诊断")
    lines.append("")
    lines.append(
        f"- 前景像素数：**{contour_diagnostics['foreground_pixel_count']}**；"
        f"前景连通块（8 邻接）：**{contour_diagnostics['component_count']}**；"
        f"闭合环/孔洞（4 邻接背景）：**{contour_diagnostics['closed_loop_count']}**；"
        f"断裂缺口：**{contour_diagnostics['break_count']}**；"
        f"最大缺口宽度：{contour_diagnostics['max_gap_width_px']} px。"
    )
    if contour_diagnostics["components"]:
        rows = [
            [c["component_id"], c["pixel_count"], c["bbox_xy"], c["centroid_xy"]]
            for c in contour_diagnostics["components"]
        ]
        lines.append("")
        lines.append(_md_table(
            ["连通块", "像素数", "包围盒 [x0,y0,x1,y1]", "质心 [x,y]"], rows
        ))
    if contour_diagnostics["closed_loops"]:
        rows = [
            [loop["loop_id"], loop["pixel_count"], loop["centroid_xy"], loop["bbox_xy"]]
            for loop in contour_diagnostics["closed_loops"]
        ]
        lines.append("")
        lines.append(_md_table(
            ["闭合环", "孔洞像素数", "质心 [x,y]", "包围盒"], rows
        ))
    if contour_diagnostics["breaks"]:
        rows = [
            [b["break_id"], b["component_a"], b["component_b"],
             b["pixel_a_xy"], b["pixel_b_xy"], b["gap_distance_px"],
             b["gap_width_px"]]
            for b in contour_diagnostics["breaks"]
        ]
        lines.append("")
        lines.append(_md_table(
            ["断裂", "块A", "块B", "断裂像素A", "断裂像素B",
             "中心距(px)", "缺口宽度(px)"], rows
        ))
    else:
        lines.append("")
        lines.append("钳制后轮廓所有骨骼连通，未检测到断裂缺口。")
    lines.append("")
    lines.append("### 与未钳制初始角度投影的差异")
    lines.append("")
    lines.append(
        f"- 钳制前景 {diff_report['clamped_foreground_count']} px；"
        f"未钳制前景 {diff_report['unclamped_foreground_count']} px；"
        f"差异像素 **{diff_report['changed_pixel_count']}** "
        f"（钳制独有 {diff_report['clamped_only_count']}，"
        f"未钳制独有 {diff_report['unclamped_only_count']}）。"
    )
    lines.append(f"- 差异包围盒 `{diff_report['diff_bbox_xy']}`（[x0,y0,x1,y1]）。")
    if diff_regions:
        lines.append("")
        lines.append(_md_table(
            ["灯幕区域", "差异像素数"],
            [[region_id, count] for region_id, count in diff_regions.items()],
        ))
    lines.append("")

    lines.append("## 4. 逐轮声誉、信任与传播来源")
    lines.append("")
    for cid in reputation_result["circle_order"]:
        lines.append(f"### {cid} {circle_names.get(cid, '')}")
        lines.append("")
        rows = []
        for entry in reputation_result["series"][cid]:
            sources = "；".join(
                f"{item['from_circle']}({float(item['amount']):+.3f})"
                + ("[冻结]" if item.get("boundary_frozen") else "")
                for item in entry.get("sources", [])
            ) or "—"
            rows.append([
                entry["round"],
                f"{entry['reputation']:.6f}",
                f"{entry['trust']:.6f}",
                f"{entry['wave']:+.6f}",
                sources,
            ])
        lines.append(_md_table(
            ["轮次", "声誉分值", "信任度", "本轮波动波", "传播来源圈层（贡献量）"],
            rows,
        ))
        lines.append("")

    lines.append("### 每条传播路径的贡献依据台账")
    lines.append("")
    rows = []
    for record in reputation_result["path_ledger"]:
        rows.append([
            record["round"], record["edge_id"],
            f"{record['source_circle']}→{record['target_circle']}",
            f"{record['weight']:g}", f"{record['decay']:g}",
            f"{record['source_trust']:.6f}", f"{record['source_wave']:+.6f}",
            f"{record['amount']:+.6f}",
        ])
    lines.append(_md_table(
        ["到达轮", "边编号", "路径", "权重", "衰减",
         "来源信任", "来源波", "贡献量"], rows
    ))
    lines.append("")

    lines.append("## 5. 交涉档位裁决")
    lines.append("")
    rows = []
    for verdict in verdicts:
        boundary = (
            f"{verdict['boundary_hit']:g}（{verdict['boundary_rule']}）"
            if verdict["boundary_hit"] is not None else "—"
        )
        rows.append([
            verdict["instruction_id"], verdict["instruction_title"],
            ",".join(verdict["circle_refs"]),
            f"{verdict['basis_reputation']:.6f}",
            f"{verdict['basis_trust']:.6f}",
            f"{verdict['decision_score']:.6f}",
            boundary,
            f"{verdict['verdict_code']} {verdict['verdict_label']}",
        ])
    lines.append(_md_table(
        ["指令编号", "指令标题", "依据圈层", "声誉依据", "信任依据",
         "决策分值", "命中档位边界", "裁决结论"], rows
    ))
    lines.append("")
    lines.append(
        "边界规则：决策分值 = 0.8×声誉均值 + 0.2×100×信任均值（6 位量化）；"
        "分值恰等于边界时按 `lower_inclusive_take_upper` 归入更高一档，结论唯一且可复现。"
    )
    lines.append("")

    if incremental_report is not None:
        lines.append("## 6. 指令修改的增量重推与全量核对")
        lines.append("")
        modification = incremental_report["modification"]
        comparison = incremental_report["comparison"]
        lines.append(
            f"- 修改动作：`{modification['instruction_id']}` 的字段 "
            f"`{modification['field']}` 由 `{modification['old_value']}` "
            f"改为 `{modification['new_value']}`。"
        )
        lines.append(f"- 直接目标圈层：{', '.join(incremental_report['target_circles'])}")
        lines.append(
            f"- 圈层依赖闭包（受影响圈层 {incremental_report['closure_size']}/"
            f"{incremental_report['all_circle_count']}）："
            f"{', '.join(incremental_report['dependency_closure'])}"
        )
        lines.append(f"- 受影响交涉指令：{', '.join(incremental_report['affected_instructions'])}")
        lines.append(
            f"- 比对项：圈层-轮次字段行 {comparison['circle_round_rows']} 行、"
            f"裁决 {len(comparison['verdict_compare_rows'])} 条；"
            f"不一致数 **{comparison['mismatch_count']}**；"
            f"最大数值差 {comparison['max_abs_diff']:.3e}；"
            f"**逐项一致：{comparison['consistent']}**。"
        )
        if comparison["first_diff"]:
            lines.append(f"- 首处差异定位：`{comparison['first_diff']['path']}`")
        else:
            lines.append("- 首处差异定位：无（增量与全量逐项一致）。")
        lines.append("")
        rows = [
            [row["instruction_id"], "是" if row["in_affected_set"] else "否",
             row["incremental_code"], row["full_code"],
             f"{row['incremental_score']:.6f}", f"{row['full_score']:.6f}",
             "一致" if row["match"] else "不一致"]
            for row in comparison["verdict_compare_rows"]
        ]
        lines.append(_md_table(
            ["指令", "受影响", "增量裁决", "全量裁决",
             "增量分值", "全量分值", "核对"], rows
        ))
        lines.append("")
        if incremental_report["verdict_changes_vs_baseline"]:
            lines.append("### 修改引发的档位变化（基线 → 修改后全量）")
            lines.append("")
            rows = [
                [change["instruction_id"],
                 f"{change['baseline_code']} {change['baseline_label']} ({change['baseline_score']:.3f})",
                 f"{change['modified_code']} {change['modified_label']} ({change['modified_score']:.3f})",
                 "是（跨档）" if change.get("tier_changed") else "否（分值漂移）",
                 change["modified_boundary_hit"] if change["modified_boundary_hit"] is not None else "—"]
                for change in incremental_report["verdict_changes_vs_baseline"]
            ]
            lines.append(_md_table(
                ["指令", "基线裁决", "修改后裁决", "档位是否变化", "命中边界"], rows
            ))
            lines.append("")

    lines.append("---")
    lines.append("本报告由 `shadow_rehearsal` 基于固定种子样本自动生成，可重复运行复核。")
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out_path


def write_diagnostic_index_json(
    output_dir: str | Path, paths: dict[str, str]
) -> Path:
    return write_json(Path(output_dir) / "diagnostic_view_index.json", paths)
