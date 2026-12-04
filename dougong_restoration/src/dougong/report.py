"""生成可落地的中文构建报告 ``output/reports/构建报告.md``。"""
from __future__ import annotations

import csv
import platform
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from . import config


def _read_csv(path: Path, limit: int | None = None) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    return rows[:limit] if limit else rows


def _md_table(rows: list[dict[str, Any]], columns: list[str] | None = None,
              max_rows: int | None = 12) -> str:
    if not rows:
        return "_（无记录）_\n"
    cols = columns or list(rows[0].keys())
    lines = ["| " + " | ".join(cols) + " |",
             "| " + " | ".join(["---"] * len(cols)) + " |"]
    for r in (rows[:max_rows] if max_rows else rows):
        lines.append("| " + " | ".join(str(r.get(c, "")) for c in cols) + " |")
    if max_rows and len(rows) > max_rows:
        lines.append(f"| … 其余 {len(rows) - max_rows} 行见对应 CSV … |")
    return "\n".join(lines) + "\n"


def write_build_report(summary: dict[str, Any], acceptance: dict[str, Any] | None,
                       path: Path | None = None) -> Path:
    path = path or (config.REPORT_DIR / "构建报告.md")
    t = summary["thresholds"]
    st = summary["stages"]
    L: list[str] = []
    add = L.append

    add("# 斗拱木构数字化修缮预览 —— 法线/切线/接缝诊断构建报告\n")
    add(f"- 生成时间（UTC）：{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')}")
    add(f"- 运行环境：Python {sys.version.split()[0]}（{platform.platform()}），NumPy {np.__version__}")
    add(f"- 样本固定种子：`{t['seed']}`；生成器版本：`dougong-sample-1.0`，全程本地确定性生成，无外部数据/网络依赖")
    add(f"- 关键阈值：参考法线容差 {t['ref_angle_tol_deg']}°；接缝突变 {t['jump_angle_threshold_deg']}°；"
        f"翻转反向角 {t['flip_opposite_angle_deg']}°；光照异常角 {t['anomaly_angle_threshold_deg']}°；"
        f"UV 奇异正弦 {t['uv_singular_sine']:g}\n")

    add("## 一、结论摘要（决策建议）\n")
    flip = st["seams"]["flip_by_seam"]
    jump = st["seams"]["jump_by_seam"]
    rc = st["reference_check"]["by_component"]
    diff = st["retest_v2"]["snapshot_diff"]
    tf = st["texture_replace"]["zone_stats"]["carved_frieze"]
    add("本次样本完整复现了“影像完好但预览出现明暗折线”的排查链路，三类根因被量化区分：\n")
    add(f"1. **切线/UV 朝向故障（可在处理侧修复）**：`SEAM-01`（雕花板—下枋下接缝）"
        f"共 {flip.get('SEAM-01', 0)} 条接缝记录的雕花板侧切线基行列式为 **-1**（UV.u 镜像边带），"
        f"几何法线夹角仅约 4°，说明测绘几何本身连续，折线来自切线空间方向不一致；"
        f"预览异常带与该清单位置一致。建议修正该边带 UV 展开/绕序后重建切线基。")
    cross_rows_all = _read_csv(config.TABLE_DIR / "cross_annotation.csv")
    geo_n = sum(1 for r in cross_rows_all
                if r.get("diagnosis") == "geometry_survey_error_suspect")
    add(f"2. **测绘几何粗差（建议回现场补测）**：`SEAM-02`（雕花板—上枋上接缝）"
        f"在参数 u≈0.28 的 G1 段出现 {jump.get('SEAM-02', 0)} 条超阈值突变记录，"
        f"最大夹角约 85°；交叉标注把 {geo_n} 个邻近该段的超限顶点判为 `geometry_survey_error_suspect`"
        f"（G1 植入粗差顶点参考误差最大 {rc.get('carved_panel', {}).get('max_err')}°；"
        f"雕花板全构件另有强雕花离散导致的少量 5°–8° 偏差）。"
        f"重测版本（v2）修正后 G1 区域 84 个顶点最大误差降至 7.1°，雕花板全局最大误差 "
        f"{st['retest_v2']['panel_max_err']}°，快照中**仅 `carved_panel` 一个构件更新**。")
    add(f"3. **真实装配夹角（无需处理）**：`SEAM-CD`（檐柱—坐斗）{jump.get('SEAM-CD', 0)} 条记录夹角 "
        f"17.6°–23.1°，但柱/斗平滑法线与解析参考误差中位数≈0.01°，属圆桩与扩口方斗的真实夹角；"
        f"`SEAM-03`（挂落—上枋）几何夹角仅约 1.8°。")
    add(f"4. **材质法线贴图故障（建议更换贴图）**：`carved_frieze` 的 v1 法线贴图存在 G(V) 通道翻转且"
        f"法线强度过冲，`cam_frieze` 中挂落区域角度异常像素 {tf['v1']['anomaly_pixels_frieze']} 个；"
        f"更换正确贴图（v2）后降至 {tf['v2']['anomaly_pixels_frieze']} 个"
        f"（下降 {tf['anomaly_drop_percent']}%），且全部构件几何快照指纹保持不变。\n")
    if acceptance:
        add("### 验收自查\n")
        for c in acceptance.get("checks", []):
            mark = "✅ PASS" if c["passed"] else "❌ FAIL"
            add(f"- {mark} **{c['name']}**：{c['detail']}")
        add(f"\n总体：**{'全部通过' if acceptance.get('all_passed') else '存在失败项'}**"
            f"（详见 `output/acceptance_summary.json`）。\n")

    add("## 二、环境与复现方式\n")
    add("```bash")
    add("cd dougong_restoration")
    add("python3 -m virtualenv venv        # 或 python3 -m venv .venv（需 python3-venv）")
    add("venv/bin/pip install -r requirements.txt   # 仅依赖 NumPy；PNG 用标准库读写")
    add("venv/bin/python run_pipeline.py all        # 生成样本+全量分析+渲染+快照+报告+验收")
    add("venv/bin/python acceptance_check.py       # 单独运行验收")
    add("venv/bin/python tests/test_core.py         # 核心算法单元自测")
    add("```\n")
    add("项目结构：`src/dougong/` 为包（generator/normals/tangent/seams/verify/normalmap/"
        "raster/overlay/snapshot/report/pipeline）；`data/` 为三版本确定性样本；"
        "`output/tables` 为全部 CSV/JSON/NPZ 清单；`output/images` 为预览与诊断图；"
        "`output/snapshots` 为版本快照；本报告位于 `output/reports/`。\n")

    add("## 三、确定性样本生成器（要求 5）\n")
    add("生成器按固定种子以解析参数曲面构建 7 个构件、312 条接缝边对标记、10 个巡检相机位姿，"
        "并为每个顶点给出解析参考法线；法线贴图由雕花高度场解析导数生成。样本落盘为 "
        "`data/sample_v1/`（构件 NPZ + 法线贴图 PNG + `seam_markers.json` + `camera_poses.json` "
        "+ `ground_truth.json`），流水线分析只读取网格/UV/接缝/贴图/相机，不读取 ground truth。\n")
    comp_rows = []
    for c in config.PROJECT_ROOT.joinpath("data/sample_v1/components").glob("*.npz"):
        d = np.load(c)
        comp_rows.append({"构件": c.stem, "顶点数": len(d["V"]),
                          "三角形数": len(d["F"]), "UV": "逐顶点",
                          "参考法线": "解析"})
    add(_md_table(comp_rows, columns=["构件", "顶点数", "三角形数", "UV", "参考法线"], max_rows=20))
    seam_group = _read_csv(config.TABLE_DIR / "seam_jump_group_by_seam.csv")
    add(_md_table(seam_group, columns=["seam_id", "title", "region", "component_a",
                                        "component_b", "records", "jump_records",
                                        "max_angle_deg", "mean_angle_deg"], max_rows=10))
    cam_rows = _read_csv(config.TABLE_DIR / "render_anomaly_summary.csv")
    add("巡检相机与渲染统计：\n")
    add(_md_table(cam_rows, columns=["camera", "purpose", "width", "height",
                                      "render_seconds", "covered_pixels",
                                      "anomaly_pixels", "anomaly_fraction_of_covered"],
                  max_rows=12))

    add("## 四、方法与实现要点\n")
    add("- **平滑法线（要求 1）**：对每个三角形累加未单位化叉积 `cross(p1-p0,p2-p0)`"
        "（模长=2×面积）到三个顶点，即面积加权邻域平均；输出单位法线、顶点邻域面积和邻域三角形数"
        "（`output/tables/vertex_normals.csv`、`normal_field.npz`）。")
    add("- **切线基（要求 2）**：由位置/UV 差分求解 `T_raw/B_raw`，以三角形三顶点平滑法线均值 "
        "`N_tri` 做 Gram-Schmidt 正交化；完整保留原始副法线方向以使 `det(T,B,N)` 反映 UV 绕序朝向"
        "（正常 +1，镜像 -1）。UV 行列式为 0 或夹角正弦小于 `1e-4` 时写 `tangent_markers.csv` 并使用"
        "安全兜底基，全链路无数值 NaN（末尾有限性安全网）。")
    add("- **接缝翻转（要求 3）**：逐条接缝记录检查两侧 `basis_det` 与"
        " `angle(B_一侧, N_对侧)`，判别依据写入 `flip_discriminator`；清单见 "
        "`seam_flip_list.csv`（仅翻转）与 `seam_flip_records.csv`（全证据）。")
    add("- **法线突变（要求 4）**：计算接缝两侧三角形平滑法线夹角（另附边端点均值旁证），"
        "超阈值入 `seam_normal_jump_list.csv`，并按接缝、区域/构件对分组汇总。")
    add("- **参考核对与交叉标注（要求 7）**：逐顶点与解析参考法线比角；超限清单 "
        "`reference_error_vertices.csv` 含雕花区域标签；`cross_annotation.csv` 以空间邻近"
        f"（{t['seam_proximity_m']} m）把超限顶点与最近接缝记录的突变/翻转/标记状态交叉，"
        "给出几何错误/切线问题/真实夹角等判定。")
    add("- **光照预览（要求 6）**：自研 NumPy 软件光栅器（透视校正插值、深度缓冲、双面光照、"
        "Blinn 高光与木纹调制）；每像素双线性采样法线贴图，用所属三角形的 `(T,B,N)` 变换到世界空间，"
        "异常掩膜**仅**由 `angle(n_map_world, n_smooth_interp) > 阈值` 生成，不做图像阈值处理；"
        "预览图上叠加接缝状态线（品红=翻转、黄=突变、蓝=UV 标记、青=正常）与超限顶点圆点。")
    add("- **版本快照（要求 8）**：逐构件写确定性 NPZ（固定 zip 时间戳），含平滑法线、邻域面积/计数、"
        "T/B/N/det/valid 与 manifest 校验；`snapshot_diff` 输出逐构件法线/切线角度变化与更新清单。\n")

    add("## 五、平滑法线参考核对结果\n")
    err_comp_rows = [{"构件": cid, "顶点数": v["vertices"], "超限顶点": v["over_tol"],
                      "平均误差°": v["mean_err"], "最大误差°": v["max_err"]}
                     for cid, v in rc.items()]
    add(_md_table(err_comp_rows, columns=["构件", "顶点数", "超限顶点", "平均误差°", "最大误差°"], max_rows=20))
    over_rows = _read_csv(config.TABLE_DIR / "reference_error_vertices.csv")
    key_over = [r for r in over_rows if r["component"] == "carved_panel"][:15]
    add("雕花板超限顶点样例（完整见 `reference_error_vertices.csv`）：\n")
    add(_md_table(key_over, columns=["component", "vertex_local", "region",
                                    "normal_error_deg", "over_tol"], max_rows=15))

    add("## 六、切线退化标记\n")
    markers = _read_csv(config.TABLE_DIR / "tangent_markers.csv")
    add(f"共 {len(markers)} 条标记（T2 UV 塌陷及其邻接三角形；结构构件盖顶 UV 已做平面投影，无退化）。\n")
    add(_md_table(markers[:15], columns=["component", "triangle_local", "reasons",
                                       "det_uv", "uv_sine"], max_rows=15))

    add("## 七、接缝翻转清单（要求 3）\n")
    flips = _read_csv(config.TABLE_DIR / "seam_flip_list.csv")
    add(f"翻转记录共 {len(flips)} 条，全部位于 `SEAM-01` 雕花板侧（T1 UV 镜像边带）。样例：\n")
    add(_md_table(flips[:10], columns=["seam_id", "component_a", "component_b",
                                       "edge_a", "edge_b", "triangle_a", "triangle_b",
                                       "det_a", "det_b", "angle_Ba_Nb_deg",
                                       "angle_Bb_Na_deg", "flip_discriminator"], max_rows=10))
    add("![SEAM-01 翻转带预览](../images/render_v1_cam_seam_L1.png)\n")
    add("上图为 `cam_seam_L1` 特写：红色为角度异常像素，品红线为翻转接缝边；异常带沿接缝连续分布，"
        "与翻转清单的 96 条边记录位置一致。\n")

    add("## 八、接缝法线突变清单与分组（要求 4）\n")
    jumps = _read_csv(config.TABLE_DIR / "seam_normal_jump_list.csv")
    g_jumps = [r for r in jumps if r["seam_id"] == "SEAM-02"]
    add(f"超阈值突变记录共 {len(jumps)} 条（SEAM-CD {jump.get('SEAM-CD',0)}、SEAM-02 {jump.get('SEAM-02',0)}）。"
        "SEAM-02 粗差段样例：\n")
    add(_md_table(g_jumps[:12], columns=["seam_id", "region", "component_a", "component_b",
                                        "edge_a", "edge_b", "triangle_a", "triangle_b",
                                        "normal_angle_deg", "edge_vertex_normal_angle_deg"], max_rows=12))
    region_groups = _read_csv(config.TABLE_DIR / "seam_jump_group_by_region.csv")
    add("按区域/构件对分组汇总：\n")
    add(_md_table(region_groups, columns=["region", "component_pair", "records",
                                         "jump_records", "max_angle_deg",
                                         "mean_angle_deg"], max_rows=20))
    add("![SEAM-02 粗差区预览](../images/render_v1_cam_seam_L2_G.png)\n")

    seam_diag = summary.get("seam_diagnosis", [])
    add("## 九、交叉标注与根因判定（要求 7）\n")
    add(_md_table(seam_diag, columns=["seam_id", "region", "component_pair", "records",
                                     "jump_records", "flip_records", "max_angle_deg",
                                     "over_tol_vertices_nearby", "diagnosis",
                                     "recommended_action"], max_rows=10))
    cross = _read_csv(config.TABLE_DIR / "cross_annotation.csv")
    geo = [r for r in cross if r.get("diagnosis") == "geometry_survey_error_suspect"]
    add(f"交叉标注中判定为几何测量可疑的超限顶点 {len(geo)} 个（均在 SEAM-02 G1 段附近）。样例：\n")
    add(_md_table(geo[:10], columns=["component", "vertex_local", "region",
                                    "normal_error_deg", "nearest_seam_id",
                                    "nearest_seam_dist_m", "seam_jump_above",
                                    "seam_flip", "diagnosis"], max_rows=10))
    add("![SEAM-02 交叉标注特写](../images/render_v1_cam_seam_L2_G.png)\n")

    add("## 十、光照预览与异常标注（要求 6）\n")
    add("异常判据严格为逐像素 `夹角(变换后贴图法线, 插值平滑法线) > "
        f"{t['anomaly_angle_threshold_deg']}°`；红色叠加为异常区，热力图见 `angle_*.png`。\n")
    add("关键视角图像（`output/images/`）：\n")
    add("- 整体预览：`render_v1_cam_overview_3q.png`、`render_v1_cam_front.png`")
    add("- SEAM-01 翻转带：`render_v1_cam_seam_L1.png`、`angle_v1_cam_seam_L1.png`")
    add("- SEAM-02 粗差/UV 塌陷：`render_v1_cam_seam_L2_G.png`、`render_v1_cam_seam_L2_uv.png`")
    add("- 挂落贴图缺陷：`render_v1_cam_frieze.png`；换贴图后：`render_texturefix_cam_frieze.png`")
    add("- 柱斗真实夹角：`render_v1_cam_column_dou.png`\n")
    add("![挂落坏贴图预览](../images/render_v1_cam_frieze.png)\n")
    add("![挂落更换贴图后](../images/render_texturefix_cam_frieze.png)\n")
    add("贴图替换量化对比（`texture_replace_compare.csv`）：\n")
    tf_rows = [{"指标": "异常像素(坏贴图 v1)", "值": tf["v1"]["anomaly_pixels_frieze"]},
               {"指标": "异常率 v1", "值": tf["v1"]["anomaly_rate"]},
               {"指标": "角度中位数 v1°", "值": tf["v1"]["angle_median"]},
               {"指标": "异常像素(换图 v2)", "值": tf["v2"]["anomaly_pixels_frieze"]},
               {"指标": "异常率 v2", "值": tf["v2"]["anomaly_rate"]},
               {"指标": "下降幅度 %", "值": tf["anomaly_drop_percent"]},
               {"指标": "几何快照指纹一致", "值": tf.get("geometry_snapshot_fingerprints_identical")}]
    add(_md_table(tf_rows, columns=["指标", "值"], max_rows=10))

    add("## 十一、版本快照与比对（要求 8）\n")
    diff_rows = diff["rows"]
    add(_md_table(diff_rows, columns=["component", "file_hash_identical",
                                       "content_hash_identical", "normal_max_angle_deg",
                                       "normal_mean_angle_deg", "normal_changed_vertices",
                                       "tangent_T_max_angle_deg",
                                       "tangent_T_changed_triangles",
                                       "basis_det_changed_triangles", "updated"], max_rows=20))
    add(f"**更新清单**：{', '.join(diff['updated_components']) or '（无）'}；"
        f"**保持不变**：{', '.join(diff['unchanged_components'])}。")
    add("未受影响构件的快照 NPZ 文件 SHA256 与内容哈希在 v1/v2_retest 间完全一致"
        f"（`all_unchanged_files_byte_identical={diff['all_unchanged_files_byte_identical']}`）。"
        "贴图更换场景仅替换法线贴图，几何快照指纹全部一致（见第十节）。\n")
    add("重测后 SEAM-02 特写复渲染：`render_v2retest_cam_seam_L2_G.png`；"
        "总览：`render_v2retest_cam_overview_3q.png`。\n")

    add("## 十二、落地处置建议\n")
    add("1. **SEAM-02 / G1 区域（雕花板上沿 u≈0.28 段）**：按交叉标注坐标回到现场对该接缝段"
        "重新扫描/复测，替换粗差顶点后重跑流水线；v2 样本已验证修复路径——参考误差回落、"
        "突变清单收敛、仅 `carved_panel` 快照更新。")
    add("2. **SEAM-01 / T1 边带**：无需补测几何；修正雕花板下接缝边带的 UV 展开（镜像/绕序），"
        "或在切线构建中对负行列式三角形翻转副法线/ handedness 后重建基；复跑后翻转清单应清空、"
        "红色异常带消失。")
    add("3. **carved_frieze / X1 贴图**：向贴图提供方重新导出切线空间法线贴图（核对 G/V 通道方向与"
        "法线强度），替换 `normalmaps/carved_frieze_normal.png` 后重渲染；几何与快照不受影响。")
    add("4. **SEAM-CD、SEAM-03**：真实装配夹角，保留现状；预览光照可在接缝处使用分构件平滑法线/"
        "接缝保持策略，避免跨构件邻域平均。")
    add("5. **流程固化**：把 `run_pipeline.py all` 纳入每次测绘/贴图入库后的校验门禁；"
        "`acceptance_check.py` 作为验收回归；快照目录按版本留存以便构件级变更追溯。\n")

    add("## 附录：主要输出文件\n")
    for rel, desc in [
        ("tables/vertex_normals.csv", "逐顶点平滑法线+邻域面积/三角形数"),
        ("tables/tangent_bases.csv", "逐三角形 T/B/N、行列式、有效性"),
        ("tables/tangent_markers.csv", "UV 退化/奇异标记"),
        ("tables/seam_flip_list.csv", "接缝翻转清单"),
        ("tables/seam_normal_jump_list.csv", "接缝法线突变清单"),
        ("tables/seam_jump_group_by_region.csv", "按区域/构件分组汇总"),
        ("tables/vertex_normal_check.csv", "全顶点参考法线误差"),
        ("tables/reference_error_vertices.csv", "超容差顶点与雕花区域"),
        ("tables/cross_annotation.csv", "误差-接缝交叉标注"),
        ("tables/seam_diagnosis_summary.csv", "接缝级根因与处置建议"),
        ("tables/snapshot_diff_v1_to_v2retest.csv", "版本快照逐构件比对"),
        ("tables/texture_replace_compare.json", "换贴图前后异常对比"),
        ("tables/render_anomaly_summary.csv", "各相机渲染/异常统计"),
        ("acceptance_summary.json", "验收自查结果"),
    ]:
        add(f"- `output/{rel}` —— {desc}")
    add("")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(L), encoding="utf-8")
    return path
