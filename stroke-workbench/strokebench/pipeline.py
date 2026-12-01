"""End-to-end offline workbench pipeline and report/checklist writer."""

from __future__ import annotations

import json
import platform
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from . import __version__
from .codes import BusinessError
from .draft import load_draft
from .generator import generate_contour
from .io_utils import ensure_dir, load_json, write_json
from .layout import build_sample_sheet
from .nlparse import parse_instructions_batch
from .snapshot import save_snapshot, verify_snapshot
from .style import build_anomaly_list, build_reference_set, evaluate_redrawn_stroke
from .synth import audit_immutability, check_spacing, synthesize_glyph


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _spacing_summary(spacing: dict[str, Any]) -> dict[str, Any]:
    return {
        "spacing_ok": spacing["spacing_ok"],
        "checked_pairs": spacing["checked_pairs"],
        "baseline_min_distance_pt": spacing["baseline_min_distance_pt"],
        "conflicts": spacing["conflicts"],
    }


def run_pipeline(draft_path: str | Path, instructions_path: str | Path, out_dir: str | Path) -> dict[str, Any]:
    draft_path = Path(draft_path).resolve()
    instructions_path = Path(instructions_path).resolve()
    out = ensure_dir(out_dir)
    snapshots_dir = ensure_dir(out / "snapshots")

    draft = load_draft(draft_path)
    doc = load_json(instructions_path)
    instructions_doc = doc if isinstance(doc, dict) else {"commands": doc}

    # Requirement 1: inventory of intervals / bboxes / closure / spacing.
    inventory = build_inventory_safe(draft)
    write_json(out / "inventory.json", inventory)

    # Requirement 2: NL -> structured slots, with E_EDIT failures.
    valid_commands, edit_failures = parse_instructions_batch(instructions_doc, draft)

    touched_chars: set[str] = set()
    for parsed in valid_commands:
        touched_chars.add(parsed["slots"]["target"]["target_char"])
    for failure in edit_failures:
        target_char = failure.get("target_char")
        if target_char in draft.chars:
            touched_chars.add(target_char)
    # Only edit commands "touch" a glyph.  The sample-sheet reference list is
    # layout metadata and must not exclude those glyphs from the style set.
    for command in instructions_doc.get("commands", []):
        text = str(command.get("text") or command.get("instruction") or "")
        explicit = command.get("char") or command.get("target_char")
        if explicit and str(explicit) in draft.chars:
            touched_chars.add(str(explicit))
        for char in draft.chars:
            if char in text:
                touched_chars.add(char)

    # Requirement 7: untouched same-library reference set + statistics.
    reference = build_reference_set(draft, touched_chars)
    write_json(out / "style_reference.json", reference)

    command_results: list[dict[str, Any]] = []
    synthesized: dict[str, Any] = {}
    live_synth: dict[str, Any] = {}
    evaluations: list[dict[str, Any]] = []
    snapshot_readbacks: list[dict[str, Any]] = []

    # Requirements 3-5 and 8: generate, synthesize, gate, score, snapshot.
    for parsed in valid_commands:
        cid = parsed["command_id"]
        target = parsed["slots"]["target"]
        char = target["target_char"]
        stroke_id = target["target_stroke_id"]
        glyph = draft.glyph(char)
        assert glyph is not None
        stroke = glyph.stroke(stroke_id)
        assert stroke is not None
        source_ring = stroke.contours[0].points

        result: dict[str, Any] = {
            "command_id": cid,
            "text": parsed["text"],
            "stage": "generation",
            "status": "success",
            "business_code": None,
            "structured_slots": parsed["slots"],
            "seed": parsed["seed"],
            "steps": parsed["steps"],
            "control_coefficients": parsed["coefficients"],
            "coefficient_overrides": parsed.get("coefficient_overrides", {}),
            "generator_diagnostics": None,
            "immutability_audit": None,
            "spacing_check": None,
            "style_evaluation": None,
            "snapshot_file": None,
            "snapshot_id": None,
            "snapshot_readback": None,
        }

        generation = generate_contour(
            source_ring,
            seed=parsed["seed"],
            steps=parsed["steps"],
            coefficients=parsed["coefficients"],
        )
        result["generator_diagnostics"] = generation.diagnostics
        if not generation.diagnostics["closed"]:
            raise RuntimeError(f"command {cid}: generated contour is not closed")
        if not generation.diagnostics["curvature_continuous"]:
            raise RuntimeError(f"command {cid}: generated contour curvature not continuous")

        synth = synthesize_glyph(glyph, stroke_id, generation)
        result["immutability_audit"] = audit_immutability(glyph, synth)

        evaluation = evaluate_redrawn_stroke(
            command_id=cid,
            char=char,
            stroke_id=stroke_id,
            stroke_name=stroke.name,
            redrawn_points=generation.points,
            reference=reference,
        )
        result["style_evaluation"] = evaluation

        try:
            spacing = check_spacing(glyph, synth, draft.kerning.safe_gap_for_stroke_pair)
        except BusinessError as exc:
            result["status"] = "rejected"
            result["business_code"] = exc.code
            result["message"] = exc.message
            result["error"] = exc.to_dict()
            command_results.append(result)
            continue

        result["spacing_check"] = _spacing_summary(spacing)

        snapshot_path, snapshot_record = save_snapshot(
            snapshots_dir,
            command=parsed,
            source_contour_points=source_ring,
            generation_result=generation,
            target_bbox_pt=list(stroke.bbox),
        )
        readback = verify_snapshot(snapshot_path)
        result["snapshot_file"] = snapshot_path.name
        result["snapshot_id"] = snapshot_record["snapshot_id"]
        result["snapshot_readback"] = readback
        snapshot_readbacks.append(readback)

        synthesized[cid] = synth.to_dict()
        live_synth[cid] = synth
        evaluations.append(evaluation)
        command_results.append(result)

    # Requirement 2 failures are reported as command results too.
    for failure in edit_failures:
        command_results.append(
            {
                "command_id": failure.get("command_id"),
                "text": failure.get("text", ""),
                "stage": failure.get("stage", "parse"),
                "status": "rejected",
                "business_code": failure.get("business_code", "E_EDIT"),
                "message": failure.get("message"),
                "error": {k: v for k, v in failure.items() if k not in ("command_id", "text", "stage")},
                "structured_slots": None,
            }
        )

    # Requirement 5: anomaly list sorted by descending deviation.
    anomaly_strokes = build_anomaly_list(evaluations)

    write_json(out / "synthesized_glyphs.json", {
        "schema": "synthesized-glyphs/v1",
        "note": "Per-command synthesized glyphs; each contour carries point_sources (original|redrawn).",
        "glyphs": synthesized,
    })

    # Requirement 6: fixed-frame sample sheet layout + SVG stroke data.
    sample_config = instructions_doc.get("sample_sheet", {}) if isinstance(instructions_doc, dict) else {}
    primary_id = sample_config.get("edited_command_id")
    if primary_id not in synthesized:
        primary_id = next(iter(synthesized), None)
    layout_summary: dict[str, Any] | None = None
    if primary_id is not None:
        reference_chars = sample_config.get("reference_chars") or [
            g.char for g in draft.glyphs if g.char != live_synth[primary_id].char
        ]
        layout = build_sample_sheet(
            draft,
            live_synth[primary_id],
            list(reference_chars),
            out,
            canvas_config=sample_config.get("canvas_pt"),
            edited_command_id=primary_id,
        )
        layout_summary = {
            "schema": layout["schema"],
            "canvas_pt": layout["canvas_pt"],
            "placements": layout["placements"],
            "bbox_pair_checks": layout["bbox_pair_checks"],
            "all_actual_bboxes_disjoint": layout["all_actual_bboxes_disjoint"],
            "layout_json": "sample_layout.json",
            "svg_file": layout.get("svg_file", "sample_sheet.svg"),
            "n_stroke_render_records": len(layout["stroke_render_data"]),
        }

    counts = {"total_commands": len(command_results), "succeeded": 0, "rejected": 0,
              "E_EDIT": 0, "E_SPACING": 0, "E_SNAPSHOT": 0, "anomaly_strokes": len(anomaly_strokes)}
    for result in command_results:
        if result["status"] == "success":
            counts["succeeded"] += 1
        else:
            counts["rejected"] += 1
            code = result.get("business_code")
            if code in counts:
                counts[code] += 1

    report = {
        "schema": "strokebench-report/v1",
        "tool": "stroke-workbench",
        "version": __version__,
        "generated_at": _now(),
        "inputs": {"draft": str(draft_path), "instructions": str(instructions_path)},
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "numpy": np.__version__,
        },
        "summary": counts,
        "inventory_file": "inventory.json",
        "reference_set_file": "style_reference.json",
        "synthesized_glyphs_file": "synthesized_glyphs.json",
        "layout": layout_summary,
        "anomaly_strokes": anomaly_strokes,
        "command_results": command_results,
        "snapshot_readbacks": snapshot_readbacks,
        "outputs": {
            "report": "result_report.json",
            "inventory": "inventory.json",
            "style_reference": "style_reference.json",
            "synthesized_glyphs": "synthesized_glyphs.json",
            "sample_layout": "sample_layout.json",
            "sample_sheet_svg": "sample_sheet.svg",
            "checklist": "verification_checklist.md",
            "snapshots_dir": "snapshots/",
        },
    }
    write_json(out / "result_report.json", report)
    write_checklist(out / "verification_checklist.md", report, inventory, reference)
    return report


def build_inventory_safe(draft):
    from .draft import build_inventory
    return build_inventory(draft)


def write_checklist(
    path: Path,
    report: dict[str, Any],
    inventory: dict[str, Any],
    reference: dict[str, Any] | None = None,
) -> None:
    lines: list[str] = []
    lines.append("# 永字捺笔离线工作台 · 核验清单")
    lines.append("")
    lines.append(f"- 生成时间：{report['generated_at']}")
    lines.append(f"- 运行环境：Python {report['environment']['python']} / NumPy {report['environment']['numpy']} / {report['environment']['platform']}")
    lines.append(f"- 输入草稿：`{report['inputs']['draft']}`")
    lines.append(f"- 编辑指令：`{report['inputs']['instructions']}`")
    lines.append("")
    lines.append("## 批次总览")
    lines.append("")
    s = report["summary"]
    lines.append(f"- 指令总数：{s['total_commands']}；成功生成：{s['succeeded']}；拒绝：{s['rejected']}")
    lines.append(f"- 业务码：E_EDIT={s['E_EDIT']}，E_SPACING={s['E_SPACING']}，E_SNAPSHOT={s['E_SNAPSHOT']}")
    lines.append(f"- 异常笔画记录（按偏离度降序）：{s['anomaly_strokes']}")
    lines.append("")
    lines.append("## 1. 草稿解析与笔画清单")
    lines.append("")
    for glyph in inventory["glyphs"]:
        lines.append(f"- 字 `{glyph['char']}`：{glyph['n_contours']} 个闭合轮廓 / {glyph['n_strokes']} 个笔画区间；"
                     f"字距表安全间距 {glyph['table_stroke_safe_gap_pt']} pt")
        for st in glyph["strokes"]:
            lines.append(
                f"  - #{st['order']} `{st['stroke_id']}`（{st['name']}）区间 {st['contour_range']}，"
                f"包围盒 {st['bbox_pt']} pt（{st['bbox_width_pt']}×{st['bbox_height_pt']}），"
                f"闭合={st['closed']}（{st['closure']}），最近笔画间距="
                f"{st['min_spacing_to_other_strokes_pt']} pt（`{st['nearest_stroke_id']}`）"
            )
    lines.append("")
    lines.append("## 2. 指令结构化与 E_EDIT")
    lines.append("")
    for r in report["command_results"]:
        if r["status"] == "success":
            t = r["structured_slots"]["target"]
            th = r["structured_slots"]["thickness"]["label"]
            cu = r["structured_slots"]["curvature"]["label"]
            lines.append(f"- `{r['command_id']}` → `{t['target_char']}`/`{t['target_stroke_id']}`（第{t['stroke_order']}笔）；"
                         f"粗细={th}，曲率={cu}，系数={r['control_coefficients']}")
        else:
            error = r.get("error") or {}
            fields = error.get("conflict_fields")
            if r.get("business_code") == "E_SPACING":
                pair_text = "; ".join(
                    f"{p['pair']}({p['min_distance_pt']}<{p['safe_gap_pt']})"
                    for p in error.get("conflict_pairs", [])
                )
                detail = f"冲突笔画对={pair_text}"
            else:
                detail = f"冲突/未决字段={fields}"
            lines.append(f"- `{r['command_id']}` → **{r.get('business_code')}**，{detail}；{r.get('message')}")
    lines.append("")
    lines.append("## 3. 逐步生成与确定性")
    lines.append("")
    for r in report["command_results"]:
        if r["status"] != "success":
            continue
        d = r["generator_diagnostics"]
        lines.append(f"- `{r['command_id']}`：seed={r['seed']}，steps={r['steps']}，点数={d['n_points']}，"
                     f"闭合={d['closed']}，脊线曲率连续={d['curvature_continuous']}（最大转角跳变 "
                     f"{d['spine_max_turn_jump_rad']} rad ≤ {d['curvature_jump_limit_rad']}）")
    lines.append("- 相同指令 + 相同 seed + 相同 steps 重跑逐点一致；快照回读复现校验见第 8 节。")
    lines.append("")
    lines.append("## 4. 范围外点守恒与间距闸门")
    lines.append("")
    for r in report["command_results"]:
        if r["status"] == "success":
            a = r["immutability_audit"]
            lines.append(f"- `{r['command_id']}`：目标区间 {a['target_contour_indices']}；"
                         f"范围外轮廓逐点相等={a['non_target_contours_preserved_exactly']}；"
                         f"原值来源点 {a['original_source_point_count']} 个；间距检查通过={r['spacing_check']['spacing_ok']}")
        elif r.get("business_code") == "E_SPACING":
            pairs = (r.get("error") or {}).get("conflict_pairs", [])
            lines.append(f"- `{r['command_id']}` → **E_SPACING**，拒绝合成；冲突笔画对：")
            for p in pairs:
                lines.append(f"  - {p['pair']}：最小间距 {p['min_distance_pt']} pt < 安全间距 {p['safe_gap_pt']} pt")
    lines.append("")
    lines.append("## 5. 风格核验与异常清单（按偏离度降序）")
    lines.append("")
    ref = report["command_results"]
    if report["anomaly_strokes"]:
        lines.append("| 排名 | 指令 | 字/笔画 | 偏离度 | 宽度 z | 曲率 z | 越界类型 |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- |")
        for a in report["anomaly_strokes"]:
            lines.append(f"| {a['rank']} | `{a['command_id']}` | {a['char']}/{a['stroke_id']} | "
                         f"{a['deviation_score']} | {a['width']['robust_z']} | {a['curvature']['robust_z']} | "
                         f"{','.join(a['anomaly_types'])} |")
    else:
        lines.append("- 无越界笔画。")
    lines.append("")
    lines.append("## 6. 固定画幅排版样张")
    lines.append("")
    layout = report.get("layout")
    if layout:
        lines.append(f"- 画布 {layout['canvas_pt']['width']:g}×{layout['canvas_pt']['height']:g} pt；"
                     f"轮廓描边记录 {layout['n_stroke_render_records']} 条；SVG：`{layout['svg_file']}`")
        for p in layout["placements"]:
            lines.append(f"  - `{p['char']}`（{p['role']}）：字距表笔位 x={p['kerning_pen_x_pt']} pt → "
                         f"最终落位 x={p['final_origin_x_pt']} pt（平移 {p['placement_shift_pt']}），"
                         f"实际包围盒 {p['actual_world_bbox_pt']}")
        lines.append(f"- 任意两字实际轮廓包围盒不相交：{layout['all_actual_bboxes_disjoint']}")
    lines.append("")
    lines.append("## 7. 风格参照集")
    lines.append("")
    if reference is not None:
        lines.append(f"- 参照字（未被任何指令触及）：{', '.join(reference['reference_chars'])}")
        lines.append(f"- 参照笔画成员：{reference['n_reference_strokes']} 个；"
                     f"宽度样本 {reference['n_width_samples']} 个、曲率样本 {reference['n_curvature_samples']} 个")
        pw = reference["pool_statistics"]["width_pt"]
        pc = reference["pool_statistics"]["curvature_per_pt"]
        lines.append(f"- 宽度池统计（pt）：median={pw['median']:.2f}，q05={pw['q05']:.2f}，q95={pw['q95']:.2f}")
        lines.append(f"- 曲率池统计（1/pt）：median={pc['median']:.5f}，q05={pc['q05']:.5f}，q95={pc['q95']:.5f}")
        lines.append("- 每个参照成员的逐笔画样本与统计量见 `style_reference.json` 的 `members`。")
    lines.append("")
    lines.append("## 8. 快照持久化与回读")
    lines.append("")
    for rb in report["snapshot_readbacks"]:
        lines.append(f"- `{rb['command_id']}` → `{Path(rb['snapshot_file']).name}`：回读复现 "
                     f"ok={rb['ok']}，点数={rb['n_points']}，首个差异点={rb['first_diff_index']}")
    lines.append("")
    lines.append("## 验收复跑")
    lines.append("")
    lines.append("```bash")
    lines.append("python3 scripts/build_fixture.py")
    lines.append("python3 -m strokebench.cli run --draft data/glyph_draft.json \\")
    lines.append("  --instructions data/edit_instructions.json --out output")
    lines.append("python3 scripts/verify_acceptance.py")
    lines.append("```")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
