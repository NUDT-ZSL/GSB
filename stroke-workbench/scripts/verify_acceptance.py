#!/usr/bin/env python3
"""Acceptance harness for the stroke workbench.

Runs the real CLI entry point on the hand-crafted fixture + instruction batch
and independently asserts the acceptance criteria from the task statement:

* outside-target contour points are point-for-point unchanged (+ provenance);
* fixed seed / steps reruns are point-identical (and snapshots replay);
* out-of-range style instruction lands in the anomaly list with flags;
* E_EDIT (unknown char / stroke / contradictory thickness) with fields;
* E_SPACING with the conflicting stroke pair;
* E_SNAPSHOT read-back tamper detection with first diff point index;
* inventory, reference set, layout coordinates and bbox non-intersection.

Writes ``output/acceptance_report.json`` and exits non-zero on any failure.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from strokebench import geometry as geo  # noqa: E402
from strokebench.codes import BusinessError  # noqa: E402
from strokebench.draft import load_draft  # noqa: E402
from strokebench.generator import generate_contour  # noqa: E402
from strokebench.io_utils import load_json, write_json  # noqa: E402
from strokebench.nlparse import parse_instructions_batch  # noqa: E402
from strokebench.pipeline import run_pipeline  # noqa: E402
from strokebench.snapshot import verify_snapshot  # noqa: E402

DATA_DRAFT = ROOT / "data" / "glyph_draft.json"
DATA_INSTR = ROOT / "data" / "edit_instructions.json"
OUT = ROOT / "output"

CHECKS: list[dict] = []


def check(cid: str, name: str, condition: bool, detail: str = "") -> bool:
    ok = bool(condition)
    CHECKS.append({"id": cid, "name": name, "ok": ok, "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {cid} {name}" + (f" -- {detail}" if detail and not ok else ""))
    return ok


def run_cli(*args: str, cwd: Path = ROOT) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    return subprocess.run(
        [sys.executable, "-m", "strokebench.cli", *args],
        cwd=str(cwd), env=env, capture_output=True, text=True, timeout=180,
    )


def main() -> int:
    print("== 0. 重建确定性人工草稿并执行 CLI 入口 ==")
    sys.path.insert(0, str(ROOT / "scripts"))
    import build_fixture  # noqa: E402
    build_fixture.main()

    proc = run_cli("run", "--draft", str(DATA_DRAFT), "--instructions", str(DATA_INSTR), "--out", str(OUT))
    check("A0", "CLI run 退出码为 0 并完成批次", proc.returncode == 0, proc.stderr[-800:])
    check("A0b", "CLI 摘要包含 6 条指令与异常计数", "batch complete" in proc.stdout and "anomalies=1" in proc.stdout,
          proc.stdout[-400:])

    report = load_json(OUT / "result_report.json")
    inventory = load_json(OUT / "inventory.json")
    reference = load_json(OUT / "style_reference.json")
    layout = load_json(OUT / "sample_layout.json")
    synth_doc = load_json(OUT / "synthesized_glyphs.json")
    results_by_id = {r["command_id"]: r for r in report["command_results"]}
    draft = load_draft(DATA_DRAFT)
    instructions = load_json(DATA_INSTR)

    print("\n== 1. 草稿解析：区间 / 包围盒 / 闭合 / 间距 ==")
    yong_inv = next(g for g in inventory["glyphs"] if g["char"] == "永")
    check("B1", "永字含 8 个笔画区间与 8 个轮廓",
          yong_inv["n_strokes"] == 8 and yong_inv["n_contours"] == 8)
    na_inv = next(s for s in yong_inv["strokes"] if s["stroke_id"] == "yong-na")
    check("B2", "捺笔区间为闭合轮廓编号 [7,7] 且第 8 笔",
          na_inv["contour_range"] == [7, 7] and na_inv["order"] == 8 and na_inv["closed"] is True,
          str(na_inv["contour_range"]))
    x0, y0, x1, y1 = na_inv["bbox_pt"]
    check("B3", "捺笔包围盒为已知坐标（约 [56.06,13.23,89.77,58.12] pt）",
          abs(x0 - 56.064) < 0.01 and abs(y0 - 13.231) < 0.01 and abs(x1 - 89.769) < 0.01 and abs(y1 - 58.122) < 0.01,
          str(na_inv["bbox_pt"]))
    check("B4", "所有笔画轮廓闭合且单位为 pt、原点为基准点",
          all(s["closed"] for g in inventory["glyphs"] for s in g["strokes"])
          and inventory["units"] == "pt" and "baseline" in inventory["coordinate_origin"])
    check("B5", "逐字逐笔画间距清单包含全部笔画对",
          all(len(g["stroke_pairs"]) == len(g["strokes"]) * (len(g["strokes"]) - 1) // 2
              for g in inventory["glyphs"]))
    na_zhuo_pair = next(p for p in yong_inv["stroke_pairs"]
                        if {p["a_stroke_id"], p["b_stroke_id"]} == {"yong-na", "yong-zhuo"})
    check("B6", "基线捺-短撇间距已记录（约 4.75 pt，高于 2.0 安全间距）",
          4.0 < na_zhuo_pair["min_distance_pt"] < 5.5, str(na_zhuo_pair["min_distance_pt"]))

    print("\n== 2. 指令解析与 E_EDIT ==")
    valid, failures = parse_instructions_batch(instructions, draft)
    check("C1", "3 条正常/压力指令解析成功，3 条失败", len(valid) == 3 and len(failures) == 3,
          f"valid={len(valid)} failures={len(failures)}")
    r_unknown_char = results_by_id["cmd-edit-unknown-char"]
    check("C2", "不存在的字返回 E_EDIT 且列出 target_char",
          r_unknown_char["business_code"] == "E_EDIT"
          and "target_char" in (r_unknown_char["error"].get("conflict_fields") or []),
          json.dumps(r_unknown_char.get("error", {}), ensure_ascii=False)[:300])
    r_unknown_stroke = results_by_id["cmd-edit-unknown-stroke"]
    check("C3", "不存在的第 9 笔返回 E_EDIT 且列出 target_stroke",
          r_unknown_stroke["business_code"] == "E_EDIT"
          and "target_stroke" in (r_unknown_stroke["error"].get("conflict_fields") or []))
    r_conflict = results_by_id["cmd-edit-conflict-thickness"]
    check("C4", "同笔画互相矛盾粗细返回 E_EDIT 且冲突字段为 thickness",
          r_conflict["business_code"] == "E_EDIT"
          and r_conflict["error"].get("conflict_fields") == ["thickness"]
          and r_conflict["error"]["conflicts"][0]["values"] == ["thick", "thin"])
    for bad_id in ("cmd-edit-unknown-char", "cmd-edit-unknown-stroke", "cmd-edit-conflict-thickness"):
        check(f"C5-{bad_id}", f"{bad_id} 未生成快照",
              not list((OUT / "snapshots").glob(f"*{bad_id}*.json")))

    print("\n== 3. 范围外点逐点未变 + 来源标记 ==")
    yong_draft = draft.glyph("永")
    for cid in ("cmd-yong-na-normal", "cmd-yong-na-style-out"):
        synth = synth_doc["glyphs"][cid]
        target_indices = set(synth["replaced_contour_indices"])
        by_id = {c["contour_id"]: c for c in synth["contours"]}
        all_exact = True
        original_points = 0
        for dc in yong_draft.contours:
            sc = by_id[dc.contour_id]
            if dc.index in target_indices:
                check(f"D1-{cid}", f"{cid} 目标轮廓 {dc.contour_id} 标记为 redrawn 且点数=步数*2",
                      sc["regenerated"] is True
                      and all(s == "redrawn" for s in sc["point_sources"])
                      and len(sc["points"]) == results_by_id[cid]["steps"] * 2)
                continue
            draft_pts = dc.points
            synth_pts = np.asarray(sc["points"], dtype=float)
            exact = draft_pts.shape == synth_pts.shape and bool(np.array_equal(draft_pts, synth_pts))
            sources_ok = all(s == "original" for s in sc["point_sources"])
            all_exact = all_exact and exact and sources_ok
            original_points += len(sc["points"])
        audit = results_by_id[cid]["immutability_audit"]
        check(f"D2-{cid}", f"{cid} 目标区间外全部轮廓逐点相等且来源为 original",
              all_exact and audit["non_target_contours_preserved_exactly"] is True,
              f"original_points={original_points}")
        check(f"D3-{cid}", f"{cid} 原值来源点数=草稿非目标轮廓点数 424",
              original_points == 424 and audit["original_source_point_count"] == 424,
              str(original_points))

    print("\n== 4. 固定种子重跑逐点一致 + 快照回读 ==")
    normal_parsed = next(p for p in valid if p["command_id"] == "cmd-yong-na-normal")
    na_ring = yong_draft.stroke("yong-na").contours[0].points
    gen_a = generate_contour(na_ring, seed=normal_parsed["seed"], steps=normal_parsed["steps"],
                             coefficients=normal_parsed["coefficients"])
    gen_b = generate_contour(na_ring, seed=normal_parsed["seed"], steps=normal_parsed["steps"],
                             coefficients=normal_parsed["coefficients"])
    check("E1", "同指令/种子/步数两次生成轮廓逐点一致", np.array_equal(gen_a.points, gen_b.points))
    check("E2", "生成轮廓闭合且脊线曲率连续",
          gen_a.diagnostics["closed"] and gen_a.diagnostics["curvature_continuous"],
          json.dumps(gen_a.diagnostics, ensure_ascii=False))
    snap_path = OUT / "snapshots" / "永__yong-na__cmd-yong-na-normal.json"
    rb = verify_snapshot(snap_path)
    check("E3", "正式快照回读按参数复现一致", rb["ok"] is True and rb["first_diff_index"] is None)
    with tempfile.TemporaryDirectory(prefix="strokebench-rerun-") as tmp:
        rerun_report = run_pipeline(DATA_DRAFT, DATA_INSTR, tmp)
        rerun_snap = Path(tmp) / "snapshots" / "永__yong-na__cmd-yong-na-normal.json"
        snap_a = load_json(snap_path)["contour_points"]
        snap_b = load_json(rerun_snap)["contour_points"]
        check("E4", "整批重跑快照轮廓与首次运行逐点一致",
              np.array_equal(np.asarray(snap_a), np.asarray(snap_b)))
        check("E5", "重跑报告异常清单一致（style-out 1 条）",
              [a["command_id"] for a in rerun_report["anomaly_strokes"]] == ["cmd-yong-na-style-out"])
    proc_rb = run_cli("readback", "--snapshot", str(snap_path))
    check("E6", "CLI readback 正常快照退出码 0", proc_rb.returncode == 0 and json.loads(proc_rb.stdout)["ok"] is True,
          proc_rb.stdout[-300:] + proc_rb.stderr[-300:])

    print("\n== 5. E_SPACING 间距闸门 ==")
    r_space = results_by_id["cmd-yong-na-spacing"]
    check("F1", "极端加粗指令返回 E_SPACING",
          r_space["status"] == "rejected" and r_space["business_code"] == "E_SPACING")
    pairs = r_space["error"].get("conflict_pairs", [])
    check("F2", "E_SPACING 给出冲突笔画对 yong-na / yong-zhuo 且间距低于安全值",
          any(set(p["pair"]) == {"yong-na", "yong-zhuo"} and p["min_distance_pt"] < p["safe_gap_pt"]
              for p in pairs),
          json.dumps(pairs, ensure_ascii=False))
    check("F3", "E_SPACING 结果未持久化快照",
          not list((OUT / "snapshots").glob("*cmd-yong-na-spacing*.json")))
    r_style = results_by_id["cmd-yong-na-style-out"]
    check("F4", "越界风格指令自身间距检查通过（未被 E_SPACING 误拒）",
          r_style["status"] == "success" and r_style["spacing_check"]["spacing_ok"] is True,
          json.dumps(r_style["spacing_check"]["checked_pairs"], ensure_ascii=False)[:400])

    print("\n== 6. 风格参照集与异常清单 ==")
    check("G1", "参照集为同库未被指令触及的 水/木/禾/本 共 18 笔画",
          set(reference["reference_chars"]) == {"水", "木", "禾", "本"}
          and reference["n_reference_strokes"] == 18 and reference["touched_chars"] == ["永"],
          f"{reference['reference_chars']} / {reference['n_reference_strokes']}")
    check("G2", "参照成员均列出宽度/曲率样本与统计量",
          all(m["width_samples_pt"] and m["curvature_samples_per_pt"] and m["width_stats"] and m["curvature_stats"]
              for m in reference["members"]))
    anomalies = report["anomaly_strokes"]
    scores = [a["deviation_score"] for a in anomalies]
    check("G3", "异常清单按偏离度降序排列", scores == sorted(scores, reverse=True) and len(anomalies) >= 1, str(scores))
    anom_style = next((a for a in anomalies if a["command_id"] == "cmd-yong-na-style-out"), None)
    check("G4", "越界指令命中异常清单且宽度、曲率双越界",
          anom_style is not None and set(anom_style["anomaly_types"]) == {"width", "curvature"}
          and anom_style["width"]["out_of_bounds"] and anom_style["curvature"]["out_of_bounds"],
          json.dumps(anom_style, ensure_ascii=False)[:500] if anom_style else "missing")
    check("G5", "正常捺笔编辑不在异常清单中",
          all(a["command_id"] != "cmd-yong-na-normal" for a in anomalies))
    check("G6", "每条异常记录带 rank 与逐项偏离度",
          all(a.get("rank") == i + 1 and "width" in a and "curvature" in a for i, a in enumerate(anomalies)))

    print("\n== 7. 固定画幅排版与落位 ==")
    check("H1", "样张为固定画幅 760x340 pt 且含 5 字落位",
          layout["canvas_pt"]["width"] == 760.0 and layout["canvas_pt"]["height"] == 340.0
          and [p["char"] for p in layout["placements"]] == ["永", "水", "木", "禾", "本"])
    check("H2", "输出逐字横向落位坐标（final_origin_x_pt 单调递增）",
          [p["final_origin_x_pt"] for p in layout["placements"]] == sorted(p["final_origin_x_pt"] for p in layout["placements"]))
    boxes = [tuple(p["actual_canvas_bbox_pt"]) for p in layout["placements"]]
    disjoint = all(not geo.bbox_intersects(boxes[i], boxes[j])
                   for i in range(len(boxes)) for j in range(i + 1, len(boxes)))
    check("H3", "任何两字实际轮廓包围盒不相交（独立复算）", disjoint and layout["all_actual_bboxes_disjoint"])
    svg_path = OUT / layout.get("svg_file", "sample_sheet.svg")
    svg_text = svg_path.read_text(encoding="utf-8")
    n_polygons = svg_text.count("<polygon")
    check("H4", "SVG 样张存在且含全部轮廓描边数据与红色重绘标记",
          svg_path.exists() and n_polygons == len(layout["stroke_render_data"])
          and "#c0392b" in svg_text and "<svg" in svg_text,
          f"polygons={n_polygons} records={len(layout['stroke_render_data'])}")
    check("H5", "layout JSON 含每字轮廓的画布坐标描边数据",
          len(layout["stroke_render_data"]) >= 22 and all(len(s["canvas_points"]) >= 3 for s in layout["stroke_render_data"]))

    print("\n== 8. E_SNAPSHOT 篡改回读 ==")
    tampered = OUT / "_tampered_snapshot_test.json"
    snap_obj = load_json(snap_path)
    original_point = snap_obj["contour_points"][12][0]
    snap_obj["contour_points"][12][0] = original_point + 7.0
    write_json(tampered, snap_obj)
    try:
        proc_t = run_cli("readback", "--snapshot", str(tampered))
        payload = json.loads(proc_t.stdout)
        check("I1", "篡改快照 CLI readback 返回码 2 与 E_SNAPSHOT",
              proc_t.returncode == 2 and payload.get("business_code") == "E_SNAPSHOT",
              proc_t.stdout[-400:] + proc_t.stderr[-400:])
        check("I2", "E_SNAPSHOT 指出首个差异点序号为 12",
              payload.get("first_diff_index") == 12, str(payload.get("first_diff_index")))
        try:
            verify_snapshot(tampered)
            check("I3", "API 回读同样抛出 E_SNAPSHOT", False, "no exception")
        except BusinessError as exc:
            check("I3", "API 回读抛出 E_SNAPSHOT 且首个差异点=12",
                  exc.code == "E_SNAPSHOT" and exc.details.get("first_diff_index") == 12, str(exc.details))
    finally:
        tampered.unlink(missing_ok=True)

    print("\n== 9. 工程文件齐备 ==")
    expected_files = ["inventory.json", "result_report.json", "style_reference.json",
                      "synthesized_glyphs.json", "sample_layout.json", "sample_sheet.svg",
                      "verification_checklist.md", "snapshots/snapshot_index.json",
                      "snapshots/永__yong-na__cmd-yong-na-normal.json",
                      "snapshots/永__yong-na__cmd-yong-na-style-out.json"]
    missing = [f for f in expected_files if not (OUT / f).exists()]
    check("J1", "结果/快照/清单文件全部写出", not missing, f"missing={missing}")
    index = load_json(OUT / "snapshots" / "snapshot_index.json")
    check("J2", "快照索引登记 2 个成功命令快照", len(index["snapshots"]) == 2,
          str([e["command_id"] for e in index["snapshots"]]))

    passed = sum(1 for c in CHECKS if c["ok"])
    failed = [c for c in CHECKS if not c["ok"]]
    acceptance = {
        "schema": "acceptance-report/v1",
        "total": len(CHECKS), "passed": passed, "failed": len(failed),
        "all_passed": not failed,
        "checks": CHECKS,
    }
    write_json(OUT / "acceptance_report.json", acceptance)
    print(f"\n验收结果：{passed}/{len(CHECKS)} 通过，失败 {len(failed)}")
    if failed:
        print("失败项：")
        for c in failed:
            print(f"  - {c['id']} {c['name']} :: {c['detail']}")
        return 1
    print("全部验收项通过。报告：output/acceptance_report.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
