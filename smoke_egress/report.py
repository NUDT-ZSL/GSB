"""Artifact writers and the human-readable Chinese diagnostic report."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any, Sequence

import numpy as np

from . import __version__


def write_json(path: str | Path, payload: Any) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=False)
        handle.write("\n")
    return path


def write_csv(path: str | Path, rows: Sequence[dict[str, Any]],
              fieldnames: Sequence[str] | None = None) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if fieldnames is None:
        keys: list[str] = []
        for row in rows:
            for key in row:
                if key not in keys:
                    keys.append(key)
        fieldnames = keys
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(fieldnames),
                                extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return path


def write_npy(path: str | Path, array: np.ndarray) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    np.save(path, np.asarray(array))
    return path


def _fmt(value: Any, digits: int = 4) -> str:
    if value is None:
        return "-"
    if isinstance(value, (bool, np.bool_)):
        return "是" if bool(value) else "否"
    if isinstance(value, (int, np.integer)):
        return str(int(value))
    if isinstance(value, (float, np.floating)):
        if not np.isfinite(value):
            return "∞"
        if abs(value) >= 1000 or (0 < abs(value) < 1e-4):
            return f"{value:.3e}"
        return f"{value:.{digits}f}"
    if isinstance(value, (list, tuple)):
        return ", ".join(_fmt(v, digits) for v in value)
    return str(value)


def _md_table(headers: Sequence[str], rows: Sequence[Sequence[Any]]) -> str:
    lines = ["| " + " | ".join(headers) + " |",
             "| " + " | ".join(["---"] * len(headers)) + " |"]
    for row in rows:
        lines.append("| " + " | ".join(_fmt(v) for v in row) + " |")
    return "\n".join(lines)


def build_diagnostic_markdown(result: Any, acceptance: dict[str, Any] | None = None) -> str:
    scene = result.scene
    cfg = result.config
    ff = result.ff_report
    rad = result.rad
    tp = result.trans_report_pair
    tv = result.trans_report_view
    mono = result.monotonic
    ref_check = result.reference_check
    lines: list[str] = []
    a = lines.append

    a(f"# 含烟尘疏散通道应急照明可达照度 · 诊断报告")
    a("")
    a(f"- 内核版本：`smoke_egress {__version__}`（仅依赖 NumPy + 标准库，离线运行）")
    a(f"- 固定种子：`{scene.seed}`；场景 schema：`{scene.to_scene_dict()['schema']}`")
    a(f"- 浓度场版本：`{scene.versions.get('smoke_version')}`")
    a(f"- 光源配置版本：`{scene.versions.get('light_config_version')}`")
    a(f"- 通道：近腿 {scene.spec.lx:.1f} m + 转角 + 远腿 {scene.spec.ly:.1f} m，"
      f"宽 {scene.spec.width:.1f} m，高 {scene.spec.height:.1f} m，总长 {scene.spec.total_length:.1f} m")
    a(f"- 求解配置：形态因子 GL 阶数 {cfg.form_quad_order}（解析核对阶数 {cfg.form_analytic_order}），"
      f"透射率 Simpson 采样 {cfg.path_samples} 区间，辐射度迭代容差 {cfg.radiosity_tol:.0e}，"
      f"可见性阈值 {cfg.visibility_threshold_lux:.2f} lx")
    a("")

    # 1 validation / inventory
    a("## 1. 场景校验与面元/光源清单")
    a("")
    vr = result.validation
    a(f"校验通过：面元 {vr['patch_count']} 个；角色分布 {vr['role_counts']}；"
      f"视点 {vr['viewpoint_count']} 个；解析参考点 {vr['reference_point_count']} 个；"
      f"形态因子解析核对对 {vr['form_factor_check_count']} 个。")
    a("")
    a("面元面积预算（完整性核对）：")
    a("")
    a(_md_table(["角色", "总面积 m²"],
                [[role, area] for role, area in vr["area_by_role"].items()]))
    a("")
    a("光源列表：")
    a("")
    a(_md_table(["光源", "名称", "布点", "功率 lm", "挂载面元", "灯具面积 m²"],
                [[l["light_id"], l["name"], l["location_role"], l["power_lm"],
                  l["fixture_patch_id"], l.get("fixture_area")] for l in scene.lights]))
    a("")

    # 2 form factors
    a("## 2. 形态因子矩阵")
    a("")
    rs = ff["row_sum"]
    re_ = ff["reciprocity"]
    a(f"- 矩阵规模：{ff['n_patches']}×{ff['n_patches']}；行和范围 "
      f"[{rs['min']:.6f}, {rs['max']:.6f}]，均值 {rs['mean']:.6f}，"
      f"最大行和归一化偏差 {rs['max_abs_deviation_from_one']:.3e}（容差 {cfg.ff_rowsum_tol:.0e}）")
    a(f"- 互易性误差：最大通量误差 |A_iF_ij−A_jF_ji| = {re_['max_abs_flux_error']:.3e}；"
      f"最大相对互易误差 {re_['max_rel_reciprocity_error']:.3e}（显著对 {re_['max_rel_over_significant']:.3e}，"
      f"容差 {cfg.ff_recip_rel_tol:.0e}）")
    a(f"- 通道中心路径遮挡诊断：F>1e-6 的 {ff['active_pairs']} 对中，中心线段落在 L 形通道体积外的 "
      f"{ff['center_occluded_pairs']} 对（应为 0 或仅来自非可视反射方向）。")
    a("")
    a("逐对形态因子解析核对：")
    a("")
    check_rows = []
    for chk in ff["analytic"]:
        check_rows.append([
            chk["check_id"], chk["family"], chk["kind"],
            chk["f_analytic"], chk["f_numeric_high_order"],
            chk["abs_diff"], chk["rel_diff"], "PASS" if chk["passed"] else "FAIL"])
    a(_md_table(["核对对", "类型", "来源", "解析 F", "数值 F", "绝对差", "相对差", "结论"],
                check_rows))
    a("")
    a(f"解析核对合计：{ff['analytic_passed']}/{ff['analytic_total']} 通过。")
    a("")

    # 3 radiosity
    a("## 3. 无烟尘漫反射辐射度迭代")
    a("")
    a(f"- 迭代轮数：{rad.iterations}；收敛：{'是' if rad.converged else '否（已保留完整轨迹）'}；"
      f"最终更新残差 {rad.final_update_residual:.3e}，方程残差 {rad.final_equation_residual:.3e}")
    eb = rad.energy_balance
    a(f"- 能量平衡：发射光通量 {eb['emitted_power_W_lm']:.2f} lm，"
      f"吸收 {eb['absorbed_power_W_lm']:.3f}，吸收/发射比 {eb['balance_ratio_absorbed_over_emitted']:.6f}，"
      f"相对不平衡 {eb['relative_imbalance']:.3e}")
    a(f"- 基础照度 H0（无烟尘）：min {rad.H.min():.4f} lx / mean {rad.H.mean():.4f} lx / max {rad.H.max():.4f} lx")
    a("")
    traj_rows = [[t["iteration"], f"{t['update_residual']:.3e}",
                  f"{t['equation_residual']:.3e}", f"{t['B_max']:.4f}"]
                 for t in rad.trajectory]
    if len(traj_rows) > 24:
        traj_rows = traj_rows[:8] + [["...", "...", "...", "..."]] + traj_rows[-8:]
    a("逐轮残差轨迹（完整数据见 `radiosity_trace.json`）：")
    a("")
    a(_md_table(["轮次", "更新残差 ‖ΔB‖/‖B‖", "方程残差", "max|B|"], traj_rows))
    a("")

    # 4 transmittance
    a("## 4. 路径透射率积分与解析参考")
    a("")
    a(f"### 面元间路径（{tp['path_count']} 条）")
    a("")
    a(f"- 主积分：{tp['main_integrator']}；τ 最大 {tp['max_tau']:.3f}，"
      f"T 最小 {tp['min_transmittance']:.4f}，均值 {tp['mean_transmittance']:.4f}")
    a(f"- 与独立精确双线性网格积分参考比对：最大 |T_quad−T_ref| = "
      f"{tp['max_abs_quad_vs_exact_ref']:.3e}（容差 {cfg.trans_ref_tol:.0e}），"
      f"平均 {tp['mean_abs_quad_vs_exact_ref']:.3e}")
    a("- 采样数敏感性（梯形法，相对精确参考的最大绝对差）：")
    a("")
    a(_md_table(["采样间隔数 N", "最大|T_N−T_ref|", "平均|T_N−T_ref|"],
                [[s["samples"], s["max_abs_T_vs_exact_ref"], s["mean_abs_T_vs_exact_ref"]]
                 for s in tp["sensitivity_by_count"]]))
    a("")
    a(f"### 面元→视点路径（{tv['path_count']} 条）")
    a("")
    a(f"- 最大 |T_quad−T_ref| = {tv['max_abs_quad_vs_exact_ref']:.3e}；"
      f"采样敏感性最大 spread = {tv['max_sensitivity_spread_T']:.3e}")
    a("")

    # reference irradiance
    a("### 解析参考辐照度采样点核对")
    a("")
    ref_rows = [[r["ref_id"], r["s"], r["analytic_direct_lux"],
                 r["numeric_direct_lux"], r["abs_diff"], r["rel_diff"],
                 "PASS" if r["passed"] else "FAIL"] for r in ref_check["results"]]
    a(_md_table(["参考点", "里程 s m", "解析 E lx", "面积光源数值 E lx",
                "绝对差", "相对差", "结论"], ref_rows))
    a("")
    a(f"参考辐照度核对：{ref_check['passed']}/{ref_check['total']} 通过，"
      f"最大相对差 {ref_check['max_rel_diff']:.3e}（容差 {cfg.ref_irradiance_rel_tol:.0e}）。")
    a("")

    # 5 smoke illuminance + viewpoints
    a("## 5. 含烟尘照度合成与逐视点")
    a("")
    a(f"- 衰减方向核对（面元）：H_smoke ≤ H0 违约 {mono['patch_violations']} 个；"
      f"最小 H_smoke/H0 = {mono['patch_min_ratio']:.4f}，最大 = {mono['patch_max_ratio']:.4f}")
    a(f"- 衰减方向核对（视点）：E_smoke ≤ E_base 违约 {mono['view_violations']} 个；"
      f"最小 E_smoke/E_base = {mono['view_min_ratio']:.4f}")
    a(f"- 视点合成次序无关性：打乱面元顺序重算最大差 {result.order_check['max_abs_diff_under_patch_shuffle']:.3e}"
      f"（容差 {cfg.order_indep_tol:.0e}）；逐视点 shuffled-fsum 最大差 "
      f"{max(d['order_indep_shuffled_diff'] for d in result.view_details):.3e}")
    a("")
    vp_rows = []
    for d in result.view_details:
        seg_here = next((s for s in result.segments
                         if s["worst_vp"] == d["vp_id"] or s["vp_from"] == d["vp_id"]
                         or s["vp_to"] == d["vp_id"]), None)
        status = "-"
        if seg_here is not None:
            status = seg_here["status"]
        vp_rows.append([d["vp_id"], d["s"], d["position"][0], d["position"][1],
                         result.e_base_view[d["view_index"]], d["illuminance_lux"],
                         d["illuminance_lux"] / max(result.e_base_view[d["view_index"]], 1e-300),
                         d["contributing_patches"], status])
    a(_md_table(["视点", "s m", "x", "y", "无烟尘 E lx", "含烟尘 E lx",
                 "T_eff", "贡献面元数", "关联区段"], vp_rows))
    a("")

    # 6 visibility + recommendations
    a("## 6. 可见区段判定与调整建议")
    a("")
    inv = [s for s in result.segments if s["status"] == "invisible"]
    a(f"阈值 {cfg.visibility_threshold_lux:.2f} lx 下，共 {len(inv)}/{len(result.segments)} 个区段不可见：")
    a("")
    if inv:
        seg_rows = [[s["segment_id"], f"{s['vp_from']}→{s['vp_to']}",
                     f"{s['s_from']:.1f}–{s['s_to']:.1f}", s["length_m"],
                     s["E_min_base_lux"], s["E_min_smoke_lux"],
                     s["threshold_lux"], s["deficit_lux"], s["worst_vp"]]
                    for s in inv]
        a(_md_table(["区段", "视点区间", "里程 m", "长度 m", "无烟尘最低 E",
                     "含烟尘最低 E", "阈值", "差值(阈值−实测)", "最差点"], seg_rows))
        a("")
    for rec in result.recommendations:
        if rec.get("status") != "invisible":
            continue
        a(f"### {rec['segment_id']}（{rec['vp_range'][0]}→{rec['vp_range'][1]}，"
          f"里程 {rec['route_interval_m'][0]:.1f}–{rec['route_interval_m'][1]:.1f} m）")
        a("")
        a(f"- 实测最低照度 **{rec['measured_min_illuminance_lux']:.3f} lx**，"
          f"阈值 {rec['threshold_lux']:.2f} lx，缺口 **{rec['threshold_deficit_lux']:.3f} lx**；"
          f"安全目标（×{cfg.recommend_safety_factor}）{rec['safety_target_lux']:.2f} lx。")
        pr = rec["power_recommendation"]
        opt = next(o for o in pr["options"] if o["light_id"] == pr["preferred_light_id"])
        if opt["required_added_power_lm"] is not None:
            a(f"- 补光建议：优先提升 `{pr['preferred_light_id']}`（{pr['preferred_light_name']}）"
              f"功率 {opt['current_power_lm']:.0f} → {opt['proposed_power_lm']:.0f} lm"
              f"（需增加 {opt['required_added_power_lm']:.0f} lm，"
              f"响应 {opt['response_lux_per_lm']:.4f} lx/lm，"
              f"合法上限 {opt['legal_max_lm']:.0f} lm：{'可行' if opt['within_legal_range'] else '超限'}）。")
        ex = rec["smoke_exhaust_recommendation"]
        a(f"- 排烟建议：推断有效透射率 {ex['effective_transmittance']:.4f}（τ_eff={ex['effective_optical_depth']:.3f}）；"
          f"将烟尘消光系数场整体缩放到 κ≈{ex['target_beta_scale']:.3f}"
          f"（即降低约 {ex['required_extinction_reduction_percent']:.1f}%）可达安全目标；"
          f"排烟可行性：{'是' if ex.get('feasible_by_exhaust') else '否'}。")
        a(f"- 综合动作：**{rec['recommended_action']}** —— {rec['rationale']}")
        a("")

    # 7 incremental / snapshot (filled by verify if present)
    if acceptance is not None:
        a("## 7. 验收与修订一致性核对")
        a("")
        checks = acceptance.get("checks", {})
        acc_rows = []
        for name, check in checks.items():
            if isinstance(check, dict) and "passed" in check:
                skip = {"name", "passed", "cases", "details", "metrics", "report",
                        "versions", "pair_curve", "config", "schema", "scene_dir",
                        "run_dir", "totals", "checks"}
                bits = []
                for key, value in check.items():
                    if key in skip:
                        continue
                    if isinstance(value, (int, float, np.number)) and np.isfinite(value):
                        bits.append(f"{key}={_fmt(float(value), 3)}")
                detail = "; ".join(bits[:4])
                acc_rows.append([name, "PASS" if check["passed"] else "FAIL", detail])
        a(_md_table(["验收项", "结论", "关键指标"], acc_rows))
        a("")
        a(f"**总体验收：{'PASSED ✅' if acceptance.get('passed') else 'FAILED ❌'}**；"
          f"报告见 `acceptance.json`。")
        a("")

    a("## 附：数据文件")
    a("")
    a("- `patches.csv` / `patch_list.json`：面元清单、面积、材质与发射参数")
    a("- `lights.json`：光源列表与合法功率范围")
    a("- `form_factors.npy` / `form_factor_report.json`：形态因子矩阵与核对")
    a("- `radiosity_trace.json` / `base_illuminance.csv`：辐射度迭代轨迹与基础照度")
    a("- `transmittance_pair_paths.csv` / `transmittance_view_paths.csv` / `transmittance_report.json`")
    a("- `smoke_patch_illuminance.csv`：含烟尘逐面元照度与直接/间接分解")
    a("- `viewpoint_illuminance.csv` / `viewpoint_composite.json`：逐视点照度与深度合成台账")
    a("- `visibility_segments.csv` / `visibility_segments.json` / `recommendations.json`")
    a("- `snapshot.json` / `snapshot_manifest.json`：带版本的结果快照")
    a("")
    return "\n".join(lines)


def write_diagnostic_report(result: Any, out_dir: str | Path,
                             acceptance: dict[str, Any] | None = None) -> Path:
    path = Path(out_dir) / "diagnostic_report.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(build_diagnostic_markdown(result, acceptance), encoding="utf-8")
    return path
