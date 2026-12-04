"""Acceptance self-checks corresponding to the task's 验收 section.

Run with ``python main.py verify``.  Every check is deterministic and writes
``output/acceptance_report.txt`` (+ ``.json``).  Exit code is 0 only when all
checks pass.
"""
from __future__ import annotations

import copy
import hashlib
import io
import json
import os
import platform
import tempfile
import traceback
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .config import load_config, resolve_path, tolerances_from_config
from .diagnose import diagnose, summarize_defects
from .edits import mutate_crease_angle, mutate_crease_coord, shift_art_region
from .generator import build_sample_spec, generate_sample, render_flat_image
from .incremental import IncrementalRecomputer
from .folding import run_full_fold
from .pipeline import Workbench


@dataclass
class Check:
    cid: str
    name: str
    ok: bool
    detail: str = ""
    data: Dict[str, Any] = field(default_factory=dict)


def _png_hash(image) -> str:
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return hashlib.sha256(buf.getvalue()).hexdigest()[:16]


def _reg_map(fold) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for panel in fold["panels"].values():
        for metric in panel["registrations"]:
            out[metric["reg_id"]] = metric
    return out


def run_acceptance(cfg: Optional[Dict[str, Any]] = None,
                   work_dir: Optional[str] = None) -> Dict[str, Any]:
    cfg = cfg or load_config()
    work_dir = work_dir or tempfile.mkdtemp(prefix="foldbench_verify_")
    os.makedirs(work_dir, exist_ok=True)
    checks: List[Check] = []

    def record(cid, name, fn):
        try:
            data = fn() or {}
            checks.append(Check(cid, name, True, data.get("detail", "OK"), data))
        except Exception as exc:  # noqa: BLE001 - report all failures
            checks.append(Check(cid, name, False,
                                 f"{type(exc).__name__}: {exc}\n{traceback.format_exc()}"))

    # ---------------------------------------------------------------- C01 env
    def c01():
        import numpy
        import PIL
        import tkinter
        return {"detail": f"Python {platform.python_version()} | numpy {numpy.__version__} "
                         f"| Pillow {PIL.__version__} | Tk {tkinter.TkVersion}",
                "python": platform.python_version(), "numpy": numpy.__version__,
                "pillow": PIL.__version__, "tk": tkinter.TkVersion}
    record("C01", "运行环境（Python/NumPy/Pillow/Tkinter）", c01)

    # ------------------------------------------------------- C02 determinism
    def c02():
        spec_a = build_sample_spec(cfg)
        img_a = render_flat_image(spec_a, cfg)
        spec_b = build_sample_spec(cfg)
        img_b = render_flat_image(spec_b, cfg)
        json_a = json.dumps(spec_a, sort_keys=True, ensure_ascii=False)
        json_b = json.dumps(spec_b, sort_keys=True, ensure_ascii=False)
        assert json_a == json_b, "spec JSON differs for same seed/params"
        hash_a, hash_b = _png_hash(img_a), _png_hash(img_b)
        assert hash_a == hash_b, f"PNG hash differs: {hash_a} vs {hash_b}"
        dir_a = os.path.join(work_dir, "gen_a")
        dir_b = os.path.join(work_dir, "gen_b")
        generate_sample(cfg, dir_a)
        generate_sample(cfg, dir_b)
        with open(os.path.join(dir_a, "dieline.json"), "rb") as fh:
            json_hash_a = hashlib.sha256(fh.read()).hexdigest()
        with open(os.path.join(dir_b, "dieline.json"), "rb") as fh:
            json_hash_b = hashlib.sha256(fh.read()).hexdigest()
        png_hash_a = hashlib.sha256(open(os.path.join(dir_a, "dieline.png"), "rb").read()).hexdigest()
        png_hash_b = hashlib.sha256(open(os.path.join(dir_b, "dieline.png"), "rb").read()).hexdigest()
        assert json_hash_a == json_hash_b and png_hash_a == png_hash_b
        return {"detail": f"同参数两次生成 JSON/PNG 哈希一致（png {png_hash_a[:12]}）",
                "png_sha256": png_hash_a, "json_sha256": json_hash_a}
    record("C02", "确定性生成（固定种子同参同稿）", c02)

    # --------------------------------------------- C03 truth residual check
    project_dir = os.path.join(work_dir, "project")
    generated = generate_sample(cfg, project_dir)
    spec = generated["spec"]
    image = generated["image"]
    tolerances = tolerances_from_config(cfg)
    fold = run_full_fold(spec, cfg, image)
    defects = diagnose(fold, tolerances)
    regs = _reg_map(fold)

    def c03():
        max_clean_residual = 0.0
        checked = 0
        for panel in fold["panels"].values():
            for mark in panel["marks"]:
                mid = mark["mark_id"]
                gt = spec["ground_truth"]["mark_residuals"][mid]
                assert abs(mark["residual_px"] - gt["residual_px"]) < 1e-8, mid
                assert mark["computed_uv"] == gt["computed_uv"], mid
                raw = next(m for m in spec["marks"] if m["id"] == mid)
                injected = raw.get("injected_shift_xy", [0, 0])
                if abs(injected[0]) < 1e-9 and abs(injected[1]) < 1e-9:
                    max_clean_residual = max(max_clean_residual, mark["residual_px"])
                    checked += 1
        assert max_clean_residual < 1e-6, f"clean mark residual {max_clean_residual}"
        for mid in ("M_P0_A", "M_P0_B"):
            mark = next(m for p in fold["panels"].values() for m in p["marks"]
                        if m["mark_id"] == mid)
            expected = next(m for m in spec["marks"] if m["id"] == mid)["expected_residual_px"]
            assert abs(mark["residual_px"] - expected) < 1e-3, (mid, mark["residual_px"], expected)
            assert mark["residual_px"] > tolerances["mark_residual_px"]
        return {"detail": f"{checked} 个正常标记残差 <1e-6px；2 个注入角部标记残差 "
                          f"{next(m for p in fold['panels'].values() for m in p['marks'] if m['mark_id']=='M_P0_A')['residual_px']:.3f}px "
                          f"≈ 真值注入量 14.213px",
                "clean_max_residual": max_clean_residual,
                "injected_residual": {mid: next(m for p in fold["panels"].values()
                                                for m in p["marks"] if m["mark_id"] == mid)["residual_px"]
                                      for mid in ("M_P0_A", "M_P0_B")}}
    record("C03", "定位标记折叠残差 vs 生成器真值", c03)

    # --------------------------------------------- C04 three layouts verdict
    def c04():
        tol_o = tolerances["offset_px"]
        tol_s = tolerances["stretch_ratio"]
        cross_rows = [r for rid, r in regs.items() if r["region_id"] == "ART_CROSS"]
        assert len(cross_rows) == 2, f"cross rows {len(cross_rows)}"
        cross_panels = {r["panel_id"] for r in cross_rows}
        assert cross_panels == {"P0", "P1"}, cross_panels
        for row in cross_rows:
            assert row["stretch_u"] > 1 + tol_s, row["reg_id"]
            assert abs(row["offset_v_px"]) > tol_o, row["reg_id"]
        near = regs["ART_NEAR@P2/CV2"]
        assert abs(near["offset_u_px"] - 16.0) < 1e-6, near["offset_u_px"]
        assert abs(near["offset_u_px"]) > tol_o
        assert abs(near["stretch_u"] - 1.0) < 1e-9 and abs(near["stretch_v"] - 1.0) < 1e-9
        corner_rows = [r for r in regs.values() if r["region_id"] == "ART_CORNER"]
        assert len(corner_rows) == 6, len(corner_rows)
        corner_keys = {r["reg_id"] for r in corner_rows}
        assert {"ART_CORNER@P0/CV1", "ART_CORNER@P0/HT0"} <= corner_keys
        for row in corner_rows:
            assert row["attribution"], row["reg_id"]
            if row["panel_id"] == "P0":
                assert len(row["crosses"]) >= 2
        classes = {d["class"] for d in defects}
        assert {"offset", "stretch", "residual"} <= classes, classes
        by_class = summarize_defects(defects)["by_class"]
        # Every cross/corner registration that should be flagged is in the list.
        defect_regs = {d["reg_id"]: d for d in defects}
        assert any(d["class"] == "stretch" and d["reg_id"].startswith("ART_CROSS") for d in defects)
        assert any(d["class"] == "offset" and d["reg_id"].startswith("ART_NEAR") for d in defects)
        assert any(d["class"] == "residual" and d["region_id"].startswith("M_P0") for d in defects)
        return {"detail": f"跨缝布局：P0/P1 双面板均检出沿折边拉伸 "
                          f"{[round(r['stretch_u'],4) for r in cross_rows]} 与垂直偏移；"
                          f"近缝布局：沿边偏移 {near['offset_u_px']}px（注入 16）；"
                          f"压角布局：6 条面板-折痕登记、P0 双折痕各登记一次；"
                          f"三类缺陷计数 {by_class}",
                "by_class": by_class,
                "cross_stretch_u": [r["stretch_u"] for r in cross_rows],
                "near_offset_u": near["offset_u_px"],
                "corner_registration_count": len(corner_rows)}
    record("C04", "三类退化布局的偏移/拉伸/残差判定", c04)

    # ------------------------------------- C05 incremental vs full per panel
    inc_spec = copy.deepcopy(spec)
    inc_image = render_flat_image(inc_spec, cfg)
    cache = run_full_fold(inc_spec, cfg, inc_image)["panels"]
    inc_log: List[Dict[str, Any]] = []

    def c05():
        nonlocal inc_image, cache
        steps = [
            ("move CV1 +12px", lambda: mutate_crease_coord(inc_spec, "CV1", 592.0)),
            ("angle CV2 -> 84deg", lambda: mutate_crease_angle(inc_spec, "CV2", 84.0)),
            ("shift ART_CROSS dx=6", lambda: shift_art_region(inc_spec, "ART_CROSS", 6.0, 0.0)),
        ]
        for label, mutate in steps:
            change = mutate()
            inc_image = render_flat_image(inc_spec, cfg)
            engine = IncrementalRecomputer(cfg, inc_spec, inc_image, cache=cache)
            result = engine.recompute([change])
            comp = result["comparison"]
            assert comp["consistent"], json.dumps(comp, ensure_ascii=False, indent=1)
            assert comp["first_mismatch_panel"] is None
            assert comp["pixel_mismatches"] == [] and comp["metric_mismatches"] == []
            inc_log.append({
                "edit": label,
                "direct_dirty": result["plan"]["direct_dirty"],
                "dirty_panels": result["plan"]["dirty_panels"],
                "recomputed": result["recomputed_panels"],
                "checked_panels": comp["checked_panels"],
                "consistent": comp["consistent"],
            })
            cache = result["panels"]
        first = inc_log[0]
        assert set(first["direct_dirty"]) == {"P0", "P1"}, first
        assert len(first["recomputed"]) < 13, first
        return {"detail": "三次修改（折痕坐标/折角/图案位移）后局部重算与全量折叠逐面板"
                          "像素哈希与偏移量全部一致，首个不一致面板均为 None；"
                          f"首次修改仅重算 {len(first['recomputed'])}/13 个面板 "
                          f"{first['recomputed']}",
                "sequence": inc_log}
    record("C05", "局部重算 vs 全量折叠逐面板一致", c05)

    # --------------------------------------------- C06 SQLite version + diff
    def c06():
        test_cfg = copy.deepcopy(cfg)
        test_cfg["storage"] = {
            "db_path": os.path.join(work_dir, "bench.db"),
            "versions_dir": os.path.join(work_dir, "versions"),
            "sample_dir": os.path.join(work_dir, "sample"),
        }
        wb = Workbench(test_cfg)
        try:
            vid1 = wb.generate_new(label="验收 v1 初始")
            assert len(wb.store.list_versions(wb.project_id)) == 1
            loaded1 = wb.store.load_version(vid1)
            assert len(loaded1["panels"]) == 13
            assert all(p["preview_png"] for p in loaded1["panels"].values())
            assert len(loaded1["defects"]) == 19
            vdir1 = wb.export_version_files(vid1)
            assert os.path.isfile(os.path.join(vdir1, "folded_contact.png"))
            assert all(os.path.isfile(os.path.join(vdir1, f"panel_{pid}.png"))
                       for pid in loaded1["panels"])

            wb.edit_art_shift("ART_NEAR", 0.0, -8.0, label="验收 v2 近缝标签上移 8px 修正")
            vid2 = wb.current_version_id
            assert vid2 == vid1 + 1
            diff = wb.diff_versions(vid1, vid2)
            near_delta = next(
                d for pd in diff["panel_deltas"] for d in pd["registration_deltas"]
                if d["reg_id"] == "ART_NEAR@P2/CV2")
            assert abs(near_delta["fields"]["offset_u_px"]["delta"] + 8.0) < 1e-6
            assert "D-ART_NEAR@P2/CV2-offset_u_px" in diff["defect_ids_removed"]
            assert "P2" in diff["defect_panels_removed"]
            assert diff["improved"] is True
            loaded2 = wb.store.load_version(vid2)
            assert len(loaded2["defects"]) == 18
            history = wb.load_history(vid1)
            assert history["version"]["id"] == vid1 and len(history["panels"]) == 13
            versions = wb.list_versions()
            assert [v["id"] for v in versions] == [vid2, vid1]
        finally:
            wb.close()
        return {"detail": "SQLite 保存 2 个版本（13 面板仿射/指标/预览 BLOB + 缺陷清单），"
                          "历史版本可回看；v1→v2 差异检出近缝偏移 -8px、P2 偏移超差消除、"
                          "缺陷 19→18，差异判定 improved=True",
                "versions": [1, 2], "defects_v1": 19, "defects_v2": 18,
                "near_offset_delta": -8.0}
    record("C06", "SQLite 版本持久化与版本差异", c06)

    # ------------------------------------------------------- aggregate report
    passed = all(c.ok for c in checks)
    panel_table = []
    for pid, panel in fold["panels"].items():
        panel_table.append({
            "panel_id": pid,
            "name": panel["panel_name"],
            "base_crease": panel["base_crease_id"],
            "max_offset_px": panel["summary"]["max_abs_offset_px"],
            "max_stretch_deviation": panel["summary"]["max_stretch_deviation"],
            "max_mark_residual_px": panel["summary"]["max_mark_residual_px"],
            "defect_count": sum(1 for d in defects if d["panel_id"] == pid),
        })
    report = {
        "passed": passed,
        "work_dir": work_dir,
        "checks": [{"cid": c.cid, "name": c.name, "ok": c.ok, "detail": c.detail} for c in checks],
        "defect_summary": summarize_defects(defects),
        "panel_table": panel_table,
        "defects": defects,
    }
    report_path = os.path.join(resolve_path("output"), "acceptance_report.txt")
    os.makedirs(os.path.dirname(report_path), exist_ok=True)
    with open(report_path, "w", encoding="utf-8") as fh:
        fh.write(format_report(report))
    with open(report_path.replace(".txt", ".json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2, default=str)
    return report


def format_report(report: Dict[str, Any]) -> str:
    lines = []
    lines.append("=" * 78)
    lines.append("FoldBench 验收自检报告  —  包装彩盒折痕形变工作台")
    lines.append("=" * 78)
    for check in report["checks"]:
        mark = "PASS" if check["ok"] else "FAIL"
        lines.append(f"[{mark}] {check['cid']} {check['name']}")
        if check["detail"]:
            for part in str(check["detail"]).splitlines():
                lines.append(f"        {part}")
    lines.append("-" * 78)
    summary = report["defect_summary"]
    lines.append(f"默认样本错位清单：共 {summary['total']} 项  "
                 f"偏移 {summary['by_class']['offset']} / "
                 f"拉伸 {summary['by_class']['stretch']} / "
                 f"残差 {summary['by_class']['residual']}")
    lines.append("逐面板数值：")
    lines.append(f"  {'面板':<5}{'名称':<10}{'基准折痕':<9}{'最大偏移px':>11}"
                 f"{'最大拉伸偏差':>13}{'最大残差px':>11}{'缺陷数':>7}")
    for row in report["panel_table"]:
        lines.append(f"  {row['panel_id']:<5}{row['name']:<10}{str(row['base_crease']):<9}"
                     f"{row['max_offset_px']:>11.3f}{row['max_stretch_deviation']:>13.4f}"
                     f"{row['max_mark_residual_px']:>11.3f}{row['defect_count']:>7}")
    lines.append("-" * 78)
    lines.append("总体结论：" + ("全部验收项通过 ✅" if report["passed"] else "存在失败项 ❌"))
    lines.append("报告文件：output/acceptance_report.txt / .json")
    lines.append("=" * 78)
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    report = run_acceptance()
    print(format_report(report))
    return 0 if report["passed"] else 1
