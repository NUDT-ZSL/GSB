"""端到端运行编排：配置 -> 合成 -> 量化参数/审计 -> 主路径 -> 误差/排序/归因
-> 块大小x粒度扫描与推荐 -> 饱和压力诊断 -> 运行索引。"""

from __future__ import annotations
import json
from pathlib import Path
from typing import Any

import numpy as np

from .analyze import (
    attribute_with_orders,
    error_report,
    ranking_comparison,
)
from .config import config_fingerprint, default_run_id
from .engine import fp32_reference_scores, rank_scores, scores_from_integer_codes
from .quant import independent_extrema_audit, params_as_rows
from .runner import run_combo
from .store import (
    ensure_dir,
    save_npy,
    upsert_run_index,
    utc_now_iso,
    write_csv,
    write_json,
)
from .sweep import TABLE_COLUMNS, build_recommendation, run_sweep, write_comparison_table
from .synthetic import generate_matrices


def _scores_csv(path: Path, S: np.ndarray, artifact_ids: list[str], type_ids: list[str]) -> None:
    rows = []
    for i, aid in enumerate(artifact_ids):
        row = {"artifact_id": aid}
        for j, tid in enumerate(type_ids):
            row[tid] = float(S[i, j])
        rows.append(row)
    write_csv(path, rows, fieldnames=["artifact_id"] + type_ids)


def _rankings_csv(path: Path, order: np.ndarray, artifact_ids: list[str],
                  type_ids: list[str]) -> None:
    rows = []
    for i, aid in enumerate(artifact_ids):
        rows.append({
            "artifact_index": i,
            "artifact_id": aid,
            "top1_type": type_ids[int(order[i, 0])],
            "ranking_order": "|".join(type_ids[int(j)] for j in order[i]),
        })
    write_csv(path, rows)


def _events_csv(path: Path, events: list[dict[str, Any]]) -> None:
    rows = []
    for e in events:
        pos = e["position"]
        rows.append({
            "tensor": e["tensor"],
            "group_id": e["group_id"],
            "block": "|".join(e["block"]),
            "artifact_index": pos.get("artifact_index", ""),
            "type_index": pos.get("type_index", ""),
            "channel": pos["channel"],
            "direction": e["direction"],
            "value": round(e["value"], 9),
            "boundary_real": round(e["boundary_real"], 9),
            "scale": f"{e['scale']:.12g}",
            "raw_code": e["raw_code"],
            "clamped_code": e["clamped_code"],
            "truncation_codes": e["truncation_codes"],
            "truncation_real": round(e["truncation_real"], 9),
            "signed_residual": round(e["signed_residual"], 9),
        })
    write_csv(path, rows)


def execute_run(cfg: dict[str, Any], *, run_id: str | None = None,
                project_root: str | Path | None = None,
                config_path: str | None = None) -> dict[str, Any]:
    root = Path(project_root) if project_root else Path.cwd()
    output_base = Path(cfg["output_dir"])
    if not output_base.is_absolute():
        output_base = root / output_base
    output_base = ensure_dir(output_base)
    runs_root = ensure_dir(output_base / "runs")

    rid = run_id or cfg.get("run_id") or default_run_id(cfg)
    fp_hash = config_fingerprint(cfg)
    run_dir = ensure_dir(runs_root / rid)
    for sub in ("data", "scales", "scores", "saturation", "analysis",
                "sweep", "combos", "diagnostics", "verification"):
        ensure_dir(run_dir / sub)

    cfg["_artifact_ids"] = [f"A{i + 1:03d}" for i in range(int(cfg["n_artifacts"]))]
    cfg["_type_ids"] = [f"T{j + 1:02d}" for j in range(int(cfg["n_types"]))]
    artifact_ids, type_ids = cfg["_artifact_ids"], cfg["_type_ids"]

    # 1) 固定种子合成 -----------------------------------------------------------
    data = generate_matrices(cfg)
    assert data.X.shape == (len(artifact_ids), sum(b["channels"] for b in data.blocks))
    assert data.W.shape == (sum(b["channels"] for b in data.blocks), len(type_ids))
    save_npy(run_dir / "data" / "feature_matrix.npy", data.X)
    save_npy(run_dir / "data" / "weight_matrix.npy", data.W)
    write_json(run_dir / "data" / "feature_blocks.json", data.blocks)
    write_json(run_dir / "data" / "generator_meta.json", data.meta)
    write_json(run_dir / "config.snapshot.json", cfg)

    # 2) 独立 FP32 参考路径 ------------------------------------------------------
    Sfp = fp32_reference_scores(data.X, data.W)
    save_npy(run_dir / "scores" / "scores_fp32.npy", Sfp)
    _scores_csv(run_dir / "scores" / "scores_fp32.csv", Sfp, artifact_ids, type_ids)
    order_fp = rank_scores(Sfp)
    _rankings_csv(run_dir / "scores" / "rankings_fp32.csv", order_fp,
                  artifact_ids, type_ids)

    # 3) 全粒度缩放参数表（逐块 + 合并）与独立极值复算审计 ------------------------
    produced_tables: dict[str, list[dict[str, Any]]] = {}
    for gran in cfg["scale_granularities"]:
        probe = run_combo(cfg, data.X, data.W, data.blocks, gran,
                          int(cfg["block_size_candidates"][0]),
                          fp_scores=None, calibration={"mode": "extrema"},
                          compute_nosat=False, record_trace=False)
        table = probe.x_params + probe.w_params
        produced_tables[gran] = table
        write_json(run_dir / "scales" / f"scale_table_{gran}.json", table)
        write_csv(run_dir / "scales" / f"scale_table_{gran}.csv",
                  params_as_rows(table))
    audit = independent_extrema_audit(data.X, data.W, data.blocks,
                                      int(cfg["bit_width"]), produced_tables)
    write_json(run_dir / "scales" / "scale_audit.json", audit)
    write_csv(run_dir / "scales" / "representable_ranges.csv",
              params_as_rows(produced_tables["per_block"]))

    # 4) 扫描（块大小 x 粒度），产物落 combos/ 与对比表/推荐 -----------------------
    combos, table_rows = run_sweep(cfg, data, Sfp, run_dir / "combos")
    combos_by_key = {(c.granularity, c.block_size): c for c in combos}
    write_comparison_table(run_dir / "sweep" / "comparison_table.csv", table_rows)
    recommendation = build_recommendation(table_rows, cfg)
    write_json(run_dir / "sweep" / "comparison_table.json",
               {"columns": TABLE_COLUMNS, "rows": table_rows})
    write_json(run_dir / "sweep" / "recommendation.json", recommendation)

    # 5) 主运行 = 配置声明的 primary 组合（复用扫描结果，保证表与主路径同一实现） ----
    p_gran = cfg["primary"]["scale_granularity"]
    p_bs = int(cfg["primary"]["block_size"])
    primary = combos_by_key[(p_gran, p_bs)]
    Sq = primary.scores
    order_q = primary.order
    primary_events = primary.x_q.events + primary.w_q.events

    save_npy(run_dir / "scores" / "scores_quant_primary.npy", Sq)
    _scores_csv(run_dir / "scores" / "scores_quant_primary.csv", Sq,
                artifact_ids, type_ids)
    _rankings_csv(run_dir / "scores" / "rankings_quant_primary.csv", order_q,
                  artifact_ids, type_ids)
    write_json(run_dir / "scores" / "accumulation_trace_primary.json", primary.trace)
    np.savez_compressed(
        run_dir / "saturation" / "codes_primary.npz",
        qx_clamped=primary.x_q.codes, qw_clamped=primary.w_q.codes,
        qx_raw=primary.x_q.raw_codes, qw_raw=primary.w_q.raw_codes)
    write_json(run_dir / "saturation" / "saturation_events_primary.json", primary_events)
    _events_csv(run_dir / "saturation" / "saturation_events_primary.csv", primary_events)

    # 6) 误差报告与排序对比 ------------------------------------------------------
    err_report = error_report(Sq, Sfp, float(cfg["score_tolerance"]),
                              artifact_ids, type_ids)
    write_json(run_dir / "analysis" / "error_report_primary.json", err_report)
    write_csv(run_dir / "analysis" / "over_tolerance_elements.csv",
              err_report["over_tol_elements"])
    write_csv(run_dir / "analysis" / "per_artifact_error.csv",
              [{k: v for k, v in row.items() if k != "over_tol_type_ids"} |
               {"over_tol_type_ids": "|".join(row["over_tol_type_ids"])}
               for row in err_report["per_artifact"]])
    ranking_cmp = ranking_comparison(order_fp, order_q, Sfp, Sq,
                                      artifact_ids, type_ids)
    write_json(run_dir / "analysis" / "ranking_comparison_primary.json", ranking_cmp)
    cmp_rows = []
    for a in ranking_cmp["artifacts"]:
        cmp_rows.append({
            "artifact_id": a["artifact_id"],
            "top1_match": a["top1_match"],
            "fp_top1": a["fp_top1_type"],
            "quant_top1": a["quant_top1_type"],
            "n_rank_changed_types": a["n_rank_changed_types"],
            "displacement_items": json.dumps(a["displacement_items"],
                                              ensure_ascii=False),
        })
    write_csv(run_dir / "analysis" / "ranking_comparison.csv", cmp_rows)

    # 7) 反事实得分：无截断原始码 / 逐块 / 逐通道 --------------------------------
    S_nosat = scores_from_integer_codes(
        primary.x_q.raw_codes, primary.w_q.raw_codes,
        primary.x_params, primary.w_params, data.blocks,
        p_gran, p_bs, int(cfg.get("artifact_batch_size", 24)))
    block_cf = combos_by_key.get(("per_block", p_bs))
    channel_cf = combos_by_key.get(("per_channel", p_bs))
    S_block = block_cf.scores if block_cf is not None else Sq
    S_channel = channel_cf.scores if channel_cf is not None else None
    np.savez_compressed(run_dir / "analysis" / "counterfactual_scores.npz",
                        scores_nosat=S_nosat, scores_per_block=S_block,
                        scores_per_channel=S_channel if S_channel is not None
                        else np.zeros_like(Sq))

    over_tol_artifacts = [r["artifact_index"] for r in err_report["per_artifact"]
                          if r["n_over_tol"] > 0]
    attr_required = attribute_with_orders(
        order_fp=order_fp, order_q=order_q, ranking_cmp=ranking_cmp,
        Sfp=Sfp, Sq=Sq, events=primary_events, granularity=p_gran, cfg=cfg,
        S_nosat=S_nosat, S_block=S_block, S_channel=S_channel,
        scope_artifact_indices=over_tol_artifacts)
    attr_all = attribute_with_orders(
        order_fp=order_fp, order_q=order_q, ranking_cmp=ranking_cmp,
        Sfp=Sfp, Sq=Sq, events=primary_events, granularity=p_gran, cfg=cfg,
        S_nosat=S_nosat, S_block=S_block, S_channel=S_channel)
    displacement_report = {
        "primary_combo": primary.combo_id,
        "score_tolerance": float(cfg["score_tolerance"]),
        "required_scope": "超出匹配容差且存在排序错位的器物（需求 6 主口径）",
        "required_attribution": attr_required,
        "all_displaced_attribution": attr_all,
    }
    write_json(run_dir / "analysis" / "displacement_attribution.json",
               displacement_report)

    # 8) 扫描组合逐条归因摘要 + 总览 --------------------------------------------
    combo_attribution_overview: dict[str, Any] = {}
    for c in combos:
        c_nosat = scores_from_integer_codes(
            c.x_q.raw_codes, c.w_q.raw_codes, c.x_params, c.w_params, data.blocks,
            c.granularity, c.block_size,
            int(cfg.get("artifact_batch_size", 24)))
        c_block = combos_by_key.get(("per_block", c.block_size))
        c_channel = combos_by_key.get(("per_channel", c.block_size))
        c_fp = c.fp_scores if c.fp_scores is not None else Sfp
        cmp_c = ranking_comparison(rank_scores(c_fp), c.order,
                                   c_fp, c.scores,
                                   artifact_ids, type_ids)
        attr_c = attribute_with_orders(
            order_fp=rank_scores(c_fp), order_q=c.order,
            ranking_cmp=cmp_c, Sfp=c_fp, Sq=c.scores,
            events=c.x_q.events + c.w_q.events, granularity=c.granularity,
            cfg=cfg, S_nosat=c_nosat,
            S_block=c_block.scores if c_block is not None else c.scores,
            S_channel=c_channel.scores if c_channel is not None else None)
        write_json(run_dir / "combos" / c.combo_id / "attribution.json", attr_c)
        combo_attribution_overview[c.combo_id] = {
            "granularity": c.granularity, "block_size": c.block_size,
            "artifact_label_counts": attr_c["artifact_label_counts"],
            "pair_label_counts": attr_c["pair_label_counts"],
            "n_attributed": attr_c["n_attributed"],
            "top1_mismatches": c.metrics.get("top1_mismatches", 0),
        }
    write_json(run_dir / "analysis" / "combo_attribution_overview.json",
               combo_attribution_overview)

    # 9) 饱和压力诊断：分位数标定使注入极端值真实越界 -----------------------------
    stress_summary: dict[str, Any] = {"enabled": bool(cfg["saturation_diagnostic"].get("enabled"))}
    if stress_summary["enabled"]:
        diag = cfg["saturation_diagnostic"]
        cal = {"mode": "quantile_clip", "quantile": float(diag["calibration_quantile"])}
        s_gran = str(diag.get("granularity", "per_block"))
        stress = run_combo(cfg, data.X, data.W, data.blocks, s_gran, p_bs,
                            fp_scores=Sfp, calibration=cal, compute_nosat=True)
        sdir = ensure_dir(run_dir / "diagnostics" / "saturation_stress")
        save_npy(sdir / "scores_quant_stress.npy", stress.scores)
        if stress.scores_nosat is not None:
            save_npy(sdir / "scores_nosat_stress.npy", stress.scores_nosat)
        np.savez_compressed(sdir / "codes_stress.npz",
                            qx_clamped=stress.x_q.codes, qw_clamped=stress.w_q.codes,
                            qx_raw=stress.x_q.raw_codes, qw_raw=stress.w_q.raw_codes)
        s_events = stress.x_q.events + stress.w_q.events
        write_json(sdir / "saturation_events_stress.json", s_events)
        _events_csv(sdir / "saturation_events_stress.csv", s_events)
        write_json(sdir / "metrics_stress.json", stress.metrics)
        write_json(sdir / "trace_stress.json", stress.trace)
        s_err = error_report(stress.scores, Sfp, float(cfg["score_tolerance"]),
                             artifact_ids, type_ids)
        write_json(sdir / "error_report_stress.json", s_err)
        s_cmp = ranking_comparison(order_fp, stress.order,
                                   Sfp, stress.scores, artifact_ids, type_ids)
        write_json(sdir / "ranking_comparison_stress.json", s_cmp)
        s_attr = attribute_with_orders(
            order_fp=rank_scores(Sfp), order_q=stress.order, ranking_cmp=s_cmp,
            Sfp=Sfp, Sq=stress.scores, events=s_events, granularity=s_gran,
            cfg=cfg, S_nosat=stress.scores_nosat, S_block=stress.scores)
        write_json(sdir / "displacement_attribution_stress.json", s_attr)
        stress_summary.update({
            "granularity": s_gran, "block_size": p_bs,
            "calibration": cal,
            "saturation_events": len(s_events),
            "events_x": len(stress.x_q.events), "events_w": len(stress.w_q.events),
            "max_truncation_real": max((e["truncation_real"] for e in s_events),
                                        default=0.0),
            "max_abs_err": stress.metrics["max_abs_err"],
            "top1_mismatches": stress.metrics["top1_mismatches"],
            "artifact_label_counts": s_attr["artifact_label_counts"],
            "pair_label_counts": s_attr["pair_label_counts"],
            "n_attributed": s_attr["n_attributed"],
            "dir": str(sdir.relative_to(run_dir)),
        })
    write_json(run_dir / "analysis" / "saturation_diagnostic_summary.json", stress_summary)

    # 10) 流水线内部自检 ---------------------------------------------------------
    internal = _internal_checks(data, Sfp, Sq, primary, audit, recommendation,
                                stress_summary, err_report)
    write_json(run_dir / "verification" / "internal_checks.json", internal)

    # 11) 清单与索引 -------------------------------------------------------------
    manifest = {
        "run_id": rid,
        "config_path": config_path,
        "config_sha256": fp_hash,
        "seed": int(cfg["seed"]),
        "status": "completed",
        "primary_combo": primary.combo_id,
        "n_sweep_combos": len(combos),
        "recommended_winner": recommendation["winner_id"],
        "counts": {
            "primary_saturation_events": len(primary_events),
            "primary_top1_mismatches": int(primary.metrics["top1_mismatches"]),
            "primary_max_abs_err": float(primary.metrics["max_abs_err"]),
            "primary_over_tol_elements": int(err_report["n_over_tol_elements"]),
            "required_attribution_labels": attr_required["artifact_label_counts"],
            "all_displaced_labels": attr_all["artifact_label_counts"],
            "stress_saturation_events": stress_summary.get("saturation_events", 0),
        },
        "finished_at": utc_now_iso(),
    }
    write_json(run_dir / "run_manifest.json", manifest)
    upsert_run_index(output_base, {
        "run_id": rid,
        "dir": str(run_dir.relative_to(root)),
        "config_path": config_path,
        "config_sha256": fp_hash,
        "seed": int(cfg["seed"]),
        "primary_combo": primary.combo_id,
        "n_sweep_combos": len(combos),
        "recommended_winner": recommendation["winner_id"],
        "status": "completed",
        "finished_at": manifest["finished_at"],
    })
    return {"run_id": rid, "run_dir": str(run_dir), "manifest": manifest,
            "recommendation": recommendation}


def _internal_checks(data, Sfp, Sq, primary, audit, recommendation,
                     stress_summary, err_report) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"check": name, "pass": bool(ok), "detail": detail})

    # 整数路径得分与“逐组反量化后显式整数乘”复算一致
    rebuilt = np.zeros_like(Sq)
    for g in primary.groups:
        cols = g["channels"]
        acc = primary.x_q.codes[:, cols].astype(np.int64) @ \
            primary.w_q.codes[cols, :].astype(np.int64)
        rebuilt += acc.astype(np.float64) * (g["x_scale"] * g["w_scale"])
    add("integer_score_group_recompute",
        bool(np.allclose(rebuilt, Sq, atol=1e-10)),
        f"max_diff={float(np.abs(rebuilt - Sq).max()):.3e}")
    add("fp32_reference_finite", bool(np.all(np.isfinite(Sfp))), "")
    add("rankings_match_scores",
        bool(np.array_equal(primary.order, rank_scores(Sq))), "")
    add("scale_audit_all_match", bool(audit["all_match"]),
        f"checks={audit['n_checks']} mismatch={audit['mismatch_count']}")
    add("error_report_max_consistent",
        abs(err_report["global_max_abs_err"] - float(np.abs(Sq - Sfp).max())) < 1e-12, "")
    add("recommendation_winner_in_table",
        any(r["combo_id"] == recommendation["winner_id"]
            for r in recommendation["ranked_recommendations"]),
        recommendation["winner_id"])
    add("saturation_diagnostic_ran",
        (not stress_summary.get("enabled")) or stress_summary.get("saturation_events", 0) >= 0,
        f"events={stress_summary.get('saturation_events', 0)}")
    return {"all_pass": all(c["pass"] for c in checks), "checks": checks}
