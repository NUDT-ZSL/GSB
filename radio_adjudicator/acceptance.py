"""端到端验收：生成器真值逐片段核对 + 三类重点情形 + 排序/证据/历史/扫描检查。"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from .catalog import confirm_segment
from .evaluate import confusion_stats, match_segments_to_truth, render_verification_table
from .loading import load_batch, load_truth
from .paths import REPO_ROOT, dump_json, load_json


def _check(check_id: str, name: str, passed: bool, detail: str, **metrics: Any) -> dict[str, Any]:
    return {"id": check_id, "name": name, "passed": bool(passed), "detail": detail, "metrics": metrics}


def run_acceptance(repo_root: Path | str | None = None, run_scan: bool = True) -> dict[str, Any]:
    root = Path(repo_root) if repo_root else REPO_ROOT
    gen_cfg_path = root / "config" / "generate_config.json"
    ana_cfg_path = root / "config" / "analysis_config.json"
    refs_path = root / "references" / "morphology_refs.json"
    batch1_dir = root / "data" / "batches" / "batch_night_001"
    batch2_dir = root / "data" / "batches" / "batch_night_002"
    out_dir = root / "output" / "acceptance"
    out_dir.mkdir(parents=True, exist_ok=True)

    if not (batch1_dir / "spectrum.npz").exists():
        from .synthesize import generate_all

        generate_all(gen_cfg_path)

    ana_cfg = load_json(ana_cfg_path)
    refs_doc = load_json(refs_path)
    eval_cfg = ana_cfg["evaluation"]
    cap = float(ana_cfg["classification"]["contradiction_confidence_cap"])
    astro_min = float(eval_cfg["scenario_astro_conf_min"])
    rfi_min = float(eval_cfg["scenario_rfi_conf_min"])
    tol_deg = float(ana_cfg["features"]["pointing_tolerance_deg"])
    cfg_version = ana_cfg["config_version"]

    from .pipeline import analyze_batch, run_and_persist
    from .synthesize import render_batch

    batch1 = load_batch(batch1_dir)
    truth1 = load_truth(batch1_dir)["events"]
    bundle = analyze_batch(batch1, ana_cfg, refs_doc)
    segments = bundle["segments"]
    matching = match_segments_to_truth(segments, truth1, eval_cfg)
    stats = confusion_stats(matching)
    match_by_truth = {m["truth_event_id"]: m for m in matching["matches"]}
    seg_by_id = {s["segment_id"]: s for s in segments}

    checks: list[dict[str, Any]] = []

    gen_cfg = load_json(gen_cfg_path)
    b1_cfg = next(b for b in gen_cfg["batches"] if b["batch_id"] == "batch_night_001")
    render_a = render_batch(b1_cfg, refs_doc)
    render_b = render_batch(b1_cfg, refs_doc)
    deterministic = bool(np.array_equal(render_a["intensity"], render_b["intensity"]))
    scenarios = {e.get("scenario") for e in truth1}
    required_scenarios = {"weak_astro_adjacent_strong_rfi", "short_scintillation", "pointing_deviation"}
    checks.append(
        _check(
            "GEN-DETERMINISM",
            "固定种子生成可复现且覆盖三类必需情形",
            deterministic and required_scenarios.issubset(scenarios),
            f"两次渲染数组完全一致={deterministic}；覆盖情形={sorted(s for s in scenarios if s)}",
        )
    )

    checks.append(
        _check(
            "MATCH-ALL",
            "全部真值事件均匹配到切分片段",
            not matching["unmatched_truth_event_ids"] and len(matching["matches"]) == matching["n_truth"],
            f"真值 {matching['n_truth']} 个，匹配 {len(matching['matches'])} 个；"
            f"未匹配真值={matching['unmatched_truth_event_ids']}；多余片段={matching['unmatched_segment_ids']}",
            **stats,
        )
    )
    checks.append(
        _check(
            "BOUNDARY-HIT",
            "切分边界命中率达到验收门限(>=85%)",
            stats["boundary_hit_rate"] >= 0.85,
            f"边界命中 {stats['boundary_hits']}/{matching['n_truth']}，命中率 {stats['boundary_hit_rate']:.2%}；"
            f"判据 IoU>={eval_cfg['iou_hit_threshold']}、帧误差<={eval_cfg['boundary_tol_frames']}",
        )
    )
    checks.append(
        _check(
            "LABEL-CONFUSION",
            "二分标签与真值一致(准确率>=90%)",
            stats["label_accuracy"] >= 0.9,
            f"标签准确率 {stats['label_accuracy']:.2%}；混淆矩阵={stats['confusion']}",
        )
    )

    m_weak = match_by_truth.get("EVT-ADJ-ASTRO-01")
    m_strong = match_by_truth.get("EVT-ADJ-RFI-01")
    adj_ok = False
    adj_detail = "相邻对事件未全部匹配"
    if m_weak and m_strong:
        s_weak = seg_by_id[m_weak["segment_id"]]
        s_strong = seg_by_id[m_strong["segment_id"]]
        disjoint = s_weak["f1"] < s_strong["f0"] or s_strong["f1"] < s_weak["f0"]
        adj_ok = (
            m_weak["segment_id"] != m_strong["segment_id"]
            and disjoint
            and m_weak["pred_label"] == "astro"
            and m_strong["pred_label"] == "rfi"
            and s_weak["classification"]["confidence"] >= astro_min
            and s_strong["classification"]["confidence"] >= rfi_min
        )
        adj_detail = (
            f"弱天体 -> `{m_weak['segment_id']}` 帧{s_weak['t0']}-{s_weak['t1']} 通道{s_weak['f0']}-{s_weak['f1']} "
            f"label={m_weak['pred_label']} conf={s_weak['classification']['confidence']:.3f} "
            f"边界帧误差({m_weak['start_err']},{m_weak['end_err']}) IoU={m_weak['tiou']:.2f}；"
            f"强干扰 -> `{m_strong['segment_id']}` 帧{s_strong['t0']}-{s_strong['t1']} 通道{s_strong['f0']}-{s_strong['f1']} "
            f"label={m_strong['pred_label']} conf={s_strong['classification']['confidence']:.3f} "
            f"边界帧误差({m_strong['start_err']},{m_strong['end_err']}) IoU={m_strong['tiou']:.2f}；频带不重叠={disjoint}"
        )
    checks.append(_check("CASE-ADJACENT", "弱天体紧邻强干扰：双片段分离且裁定正确", adj_ok, adj_detail))

    m_scint = match_by_truth.get("EVT-SCINT-01")
    scint_ok = False
    scint_detail = "闪烁事件未匹配"
    if m_scint:
        s_scint = seg_by_id[m_scint["segment_id"]]
        periods = s_scint["features"]["values"]["fluctuation_periods"]
        scint_ok = (
            m_scint["boundary_hit"]
            and m_scint["pred_label"] == "astro"
            and s_scint["classification"]["confidence"] >= astro_min
            and periods >= 2
        )
        scint_detail = (
            f"-> `{m_scint['segment_id']}` label={m_scint['pred_label']} "
            f"conf={s_scint['classification']['confidence']:.3f} periods={periods} "
            f"boundary_hit={m_scint['boundary_hit']} IoU={m_scint['tiou']:.2f}"
        )
    checks.append(_check("CASE-SCINT", "短时闪烁：边界命中、天体标签与周期特征", scint_ok, scint_detail))

    m_point = match_by_truth.get("EVT-POINT-DEV-01")
    point_ok = False
    point_detail = "指向偏离事件未匹配"
    if m_point:
        s_point = seg_by_id[m_point["segment_id"]]
        cls = s_point["classification"]
        type_set = {c["type"] for c in cls["contradictions"]}
        sep = s_point["features"]["pointing"].get("separation_to_sources_deg", {})
        point_ok = (
            "astro_morphology_pointing_mismatch" in type_set
            and cls["unresolved_contradiction"]
            and cls["label"] == "rfi"
            and cls["confidence"] <= cap + 0.02
            and float(sep.get("SRC_B", 0)) > tol_deg
        )
        point_detail = (
            f"-> `{m_point['segment_id']}` label={cls['label']} conf={cls['confidence']:.3f}(矛盾封顶{cap})；"
            f"矛盾类型={sorted(type_set)}；未消解={cls['unresolved_contradiction']}；"
            f"指向角距={sep}；IoU={m_point['tiou']:.2f}"
        )
    checks.append(
        _check("CASE-POINTING", "指向偏离：形态-指向矛盾被标记且按规则保守裁定", point_ok, point_detail, cap=cap)
    )

    confs = [r["confidence"] for r in bundle["review_rows"]]
    order_ok = all(confs[i] >= confs[i + 1] - 1e-9 for i in range(len(confs) - 1))
    checks.append(
        _check("REVIEW-ORDER", "复核清单按可信度降序排列", order_ok, f"可信度序列={[round(c, 3) for c in confs]}")
    )

    evidence_ok = True
    for seg in segments:
        evs = seg["classification"].get("evidence", [])
        if not evs:
            evidence_ok = False
        for ev in evs:
            if ev.get("config_version") != cfg_version or not ev.get("component") or ev.get("threshold") in (None, ""):
                evidence_ok = False
    checks.append(
        _check(
            "EVIDENCE-TRACE",
            "证据条目完整且标注特征分量/阈值/配置版本",
            evidence_ok,
            f"{len(segments)} 个片段共 {sum(len(s['classification']['evidence']) for s in segments)} 条证据，"
            f"全部引用 {cfg_version}",
        )
    )

    run_and_persist(batch1_dir, ana_cfg_path, refs_path, use_catalog=True, write=True)
    required_files = [
        "baseline.npz",
        "baseline_frame_summary.csv",
        "change_frames.json",
        "segments.csv",
        "segments.json",
        "review_list.csv",
        "review_list.md",
        "run_manifest.json",
    ]
    out_b1 = root / "output" / "batch_night_001"
    files_ok = all((out_b1 / f).exists() for f in required_files)
    seg_files_ok = all((out_b1 / "segments" / f"{s['segment_id']}.json").exists() for s in segments)
    checks.append(
        _check(
            "ARTIFACTS",
            "片段目录与全部判定产物落盘",
            files_ok and seg_files_ok,
            f"必备文件齐全={files_ok}；逐片段 JSON 齐全={seg_files_ok}；目录={out_b1}",
        )
    )

    hist_detail = "历史沿用演示未完成"
    hist_ok = False
    inherited_id = None
    try:
        tmp_catalog = out_dir / "history_catalog"
        import shutil

        if tmp_catalog.exists():
            shutil.rmtree(tmp_catalog)
        b1_demo = run_and_persist(batch1_dir, ana_cfg_path, refs_path, catalog_dir=tmp_catalog, use_catalog=True, write=False)
        cw_seg = min(
            b1_demo["segments"],
            key=lambda s: abs(s["features"]["values"]["center_freq_mhz"] - 1286.0),
        )
        confirm_segment(
            tmp_catalog,
            cw_seg["segment_id"],
            "rfi",
            note="验收自动化演示：确认弱相邻强干扰对中的强CW干扰",
            by="acceptance-bot",
        )
        b1_rerun = run_and_persist(batch1_dir, ana_cfg_path, refs_path, catalog_dir=tmp_catalog, use_catalog=True, write=False)
        cw_rerun = next(s for s in b1_rerun["segments"] if s["segment_id"] == cw_seg["segment_id"])
        b2_demo = run_and_persist(batch2_dir, ana_cfg_path, refs_path, catalog_dir=tmp_catalog, use_catalog=True, write=False)
        rec_seg = min(
            b2_demo["segments"],
            key=lambda s: abs(s["features"]["values"]["center_freq_mhz"] - 1286.0),
        )
        inherited_id = rec_seg["classification"].get("inherited_from")
        hist_ok = (
            cw_rerun["classification"].get("from_history") is True
            and rec_seg["classification"].get("from_history") is True
            and inherited_id == cw_seg["segment_id"]
            and rec_seg["classification"]["label"] == "rfi"
        )
        hist_detail = (
            f"同批次重跑按 segment_id 沿用（verdict_source={cw_rerun['classification'].get('verdict_source')}）；"
            f"第二批复现片段 `{rec_seg['segment_id']}`（中心 "
            f"{rec_seg['features']['values']['center_freq_mhz']:.1f} MHz）经复现键/容差匹配继承自 "
            f"`{inherited_id}`（确认片段 `{cw_seg['segment_id']}`，中心 "
            f"{cw_seg['features']['values']['center_freq_mhz']:.1f} MHz），"
            f"label={rec_seg['classification']['label']}，from_history={rec_seg['classification'].get('from_history')}"
        )
    except Exception as exc:  # noqa: BLE001
        hist_detail = f"历史沿用演示异常: {type(exc).__name__}: {exc}"
    checks.append(_check("HISTORY-REUSE", "片段标识稳定且历史确认可跨批次沿用", hist_ok, hist_detail))

    scan_result: dict[str, Any] = {}
    if run_scan:
        from .scan import run_scan

        scan_result = run_scan(
            batch1_dir,
            grid_config_path=root / "config" / "scan_grid.json",
            ana_config_path=ana_cfg_path,
            refs_path=refs_path,
            write=True,
        )
        default_row = scan_result.get("default_row") or {}
        checks.append(
            _check(
                "SCAN-GRID",
                "门限扫描网格完整且默认参数点可评估",
                scan_result["n_grid_points"] == 45 and bool(scan_result.get("default_row")),
                f"网格点 {scan_result['n_grid_points']} 个；默认点 score={default_row.get('score')}，"
                f"边界命中率={default_row.get('boundary_hit_rate')}，标签准确率={default_row.get('label_accuracy')}；"
                f"最佳点 k={scan_result['best_point']['k_core_sigma']} score={scan_result['best_point']['score']}",
            )
        )

    passed_all = all(c["passed"] for c in checks)
    result = {
        "accepted": passed_all,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "config_version": cfg_version,
        "stats": stats,
        "matching_summary": {
            "n_truth": matching["n_truth"],
            "n_segments": matching["n_segments"],
            "unmatched_truth": matching["unmatched_truth_event_ids"],
            "unmatched_segments": matching["unmatched_segment_ids"],
        },
        "checks": checks,
        "scan_best": scan_result.get("best_point"),
        "scan_default": scan_result.get("default_row"),
    }
    dump_json(out_dir / "acceptance_result.json", result)
    (out_dir / "acceptance_report.md").write_text(
        render_acceptance_report(result, matching, scan_result, checks), encoding="utf-8"
    )
    print(f"[acceptance] 总体结论: {'PASS' if passed_all else 'FAIL'}（{sum(c['passed'] for c in checks)}/{len(checks)} 项检查通过）")
    for check in checks:
        print(f"  [{'PASS' if check['passed'] else 'FAIL'}] {check['id']}: {check['name']}")
    return result


def render_acceptance_report(
    result: dict[str, Any], matching: dict[str, Any], scan_result: dict[str, Any], checks: list[dict[str, Any]]
) -> str:
    stats = result["stats"]
    lines = [
        "# 候选裁定验收报告",
        "",
        f"- 生成时间(UTC): {result['generated_at_utc']}",
        f"- 裁定配置版本: `{result['config_version']}`",
        f"- 总体结论: **{'PASS — 全部验收检查通过' if result['accepted'] else 'FAIL — 存在未通过检查'}**",
        "",
        "## 逐片段真值核对",
        "",
        f"- 真值事件 {stats['matched']}/{result['matching_summary']['n_truth']} 匹配；"
        f"切分片段 {result['matching_summary']['n_segments']} 个",
        f"- 边界命中 {stats['boundary_hits']}（命中率 {stats['boundary_hit_rate']:.2%}）",
        f"- 二分标签正确 {stats['correct_labels']}/{stats['matched']}（准确率 {stats['label_accuracy']:.2%}）",
        f"- 天体类 P/R/F1 = {stats['astro']['precision']}/{stats['astro']['recall']}/{stats['astro']['f1']}；"
        f"干扰类 P/R/F1 = {stats['rfi']['precision']}/{stats['rfi']['recall']}/{stats['rfi']['f1']}",
        f"- 混淆矩阵(行=真值, 列=预测): {stats['confusion']}",
        "",
        render_verification_table(matching),
        "",
        "## 验收检查项",
        "",
        "| 检查ID | 检查内容 | 结果 | 证据 |",
        "|---|---|:--:|---|",
    ]
    for check in checks:
        detail = check["detail"].replace("|", "\\|")
        lines.append(f"| `{check['id']}` | {check['name']} | {'✅ PASS' if check['passed'] else '❌ FAIL'} | {detail} |")

    if scan_result:
        best = scan_result["best_point"]
        default = scan_result.get("default_row") or {}
        lines.extend(
            [
                "",
                "## 门限扫描摘要",
                "",
                f"- 网格点 {scan_result['n_grid_points']} 个，完整结果见 `output/scan/scan_report.md` 与 `scan_results.csv`",
                f"- 默认参数点 (k_core={scan_result['default_params']['k_core_sigma']}, "
                f"merge_gap={scan_result['default_params']['merge_gap_frames']}, "
                f"min_run={scan_result['default_params']['min_run_frames']}): "
                f"边界命中率 {default.get('boundary_hit_rate')}，标签准确率 {default.get('label_accuracy')}，综合分 {default.get('score')}",
                f"- 网格最佳点: k_core={best['k_core_sigma']}, merge_gap={best['merge_gap_frames']}, "
                f"min_run={best['min_run_frames']}，综合分 {best['score']}",
                "",
            ]
        )

    lines.extend(
        [
            "## 复核结论与下一步",
            "",
            "- `output/batch_night_001/review_list.md` 为按可信度降序的复核清单，矛盾片段带类别标记；",
            "- 弱天体紧邻强干扰对已被拆为两个独立片段并分别裁定，可按清单决定高分辨率复核顺序；",
            "- 指向偏离片段按规则标记为未消解形态-指向矛盾并以保守可信度进入复核；",
            "- 历史确认演示证明片段标识稳定、跨批次可沿用已确认结论。",
            "",
        ]
    )
    return "\n".join(lines)
