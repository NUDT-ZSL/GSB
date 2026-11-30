"""增量追加新批次日志。

两条路径:
  快速路径 (fast): 已训练模型与校准器冻结, 复用既有时间戳划分;
    仅对落入评估窗口 (或之后) 的新数据重算指标、分层 ECE 与阈值建议,
    并做漂移检测; 输出跳过重训的依据与耗时。
  全量重训 (retrain): 漂移超阈值, 或新数据落入训练/校准窗口时,
    重新切分并完整重训 CTR/CVR 与校准器, 输出触发依据与耗时。
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from . import db as dbmod
from .calibrate import IsotonicCalibrator, brier_score
from .config import Config
from .drift import detect_drift
from .errors import ErrorCollector
from .metrics import auc_rank, grouped_report, ndcg_at_k
from .model import LogisticModel, build_feature_matrix
from .pipeline import Timer, _utc_now, _write_json, ingest_batch, run_training_core
from .split import apply_existing_split
from .thresholds import recommend_tiers


def _load_artifacts(conn) -> dict:
    keys = [
        "split_meta",
        "ctr_model",
        "ctr_calibrator",
        "sampling_stats",
        "config",
        "last_run",
    ]
    arts = {k: dbmod.get_meta(conn, k) for k in keys}
    return arts


def _fast_path_report(
    *,
    conn,
    all_events: list[dict],
    new_events: list[dict],
    artifacts: dict,
    config: Config,
    out_dir: Path,
    batch_id: str,
    run_id: str,
    collector: ErrorCollector,
    timer: Timer,
) -> dict:
    split_meta = artifacts["split_meta"]
    train, calib, eval_events, held = apply_existing_split(all_events, split_meta)
    new_ids = {e["request_id"] for e in new_events}
    affected_eval = [e for e in eval_events if e["request_id"] in new_ids]
    affected_held = [e for e in held if e["request_id"] in new_ids]

    ctr_model = LogisticModel.from_artifact(artifacts["ctr_model"])
    calibrator = IsotonicCalibrator.from_artifact(artifacts["ctr_calibrator"])

    # 模型冻结: 仅做预测, 不更新参数
    x_eval = timer.run(
        "fast_predict",
        lambda: build_feature_matrix(eval_events, config.feature_columns),
    )
    raw = ctr_model.predict_proba(x_eval)
    cal = calibrator.predict(raw)
    y = np.array([e["clicked"] for e in eval_events], dtype=float)

    groups = timer.run(
        "fast_grouped_ece",
        lambda: grouped_report(
            train_events=train,
            eval_events=eval_events,
            eval_probs=cal,
            dimensions=[
                ("user_segment", "user_segment"),
                ("category", "category"),
                ("position", "position"),
            ],
            n_bins=config.ece_bins,
            prior_drift_threshold=config.drift_prior_threshold,
        ),
    )
    ndcg = timer.run(
        "fast_ndcg", lambda: ndcg_at_k(eval_events, cal, config.ndcg_k)
    )
    tiers = timer.run(
        "fast_thresholds", lambda: recommend_tiers(cal, config)
    )

    drift_target = affected_eval + affected_held
    drift = timer.run(
        "fast_drift_check",
        lambda: detect_drift(
            baseline_events=train,
            target_events=drift_target or eval_events,
            config=config,
        ),
    )

    report = {
        "status": "ok",
        "path": "fast",
        "run_id": run_id,
        "batch_id": batch_id,
        "generated_at": _utc_now(),
        "decision_basis": [
            "复用 run_meta 中冻结的 CTR 模型与 PAV 校准器, 参数未更新",
            "复用既有切分边界, 仅重算评估窗口及之后受影响数据的指标与分群报告",
            f"新增 {len(new_events)} 条; 落入评估窗口 {len(affected_eval)} 条, "
            f"评估窗口之后 {len(affected_held)} 条",
        ],
        "timing_seconds": timer.records,
        "n_new_events": len(new_events),
        "affected_eval_ids": [e["request_id"] for e in affected_eval],
        "held_out_after_eval_ids": [e["request_id"] for e in affected_held],
        "recomputed_metrics": {
            "ctr_auc_calibrated": auc_rank(y, cal),
            "eval_brier_calibrated": brier_score(y, cal),
            "ndcg_at_k": ndcg,
        },
        "grouped_reports": groups,
        "tier_recommendation": tiers,
        "drift_check": drift,
        "errors": collector.summary(),
    }
    _write_json(out_dir / "incremental_report.json", report)
    dbmod.upsert_meta(
        conn,
        "last_incremental",
        {"run_id": run_id, "path": "fast", "at": report["generated_at"]},
        report["generated_at"],
    )
    conn.commit()
    return report


def run_incremental(
    *,
    log_path: str | Path,
    db_path: str | Path,
    out_dir: str | Path,
    batch_id: str,
    config: Config | None = None,
) -> dict:
    config = config or Config()
    out_dir = Path(out_dir)
    run_id = f"inc-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}"
    collector = ErrorCollector()
    timer = Timer()

    conn, all_events, collector, ingest_timer, run_id, batch_size = timer.run(
        "ingest",
        lambda: ingest_batch(
            log_path=log_path,
            db_path=db_path,
            batch_id=batch_id,
            config=config,
            run_id=run_id,
            collector=collector,
        ),
    )
    timer.merge(ingest_timer)
    new_events = [e for e in all_events if e["batch_id"] == batch_id]

    try:
        artifacts = _load_artifacts(conn)
        required = ["split_meta", "ctr_model", "ctr_calibrator"]
        missing = [k for k in required if artifacts.get(k) is None]
        if missing:
            basis = f"缺少已持久化工件 {missing}, 无法走快速路径"
            result = timer.run(
                "full_retrain",
                lambda: run_training_core(
                    conn=conn,
                    all_events=all_events,
                    out_dir=out_dir,
                    batch_id=batch_id,
                    config=config,
                    run_id=run_id,
                    collector=collector,
                    timer=timer,
                    batch_size=batch_size,
                ),
            )
            result["incremental"] = {
                "path": "retrain",
                "decision_basis": [basis],
                "timing_seconds": timer.records,
            }
            _write_json(out_dir / "incremental_report.json", result["incremental"])
            return result

        split_meta = artifacts["split_meta"]
        tr_hi = split_meta["train_ts_range"][1]
        ca_hi = split_meta["calib_ts_range"][1]
        ev_hi = split_meta["eval_ts_range"][1]
        touches_train_or_calib = any(e["ts"] <= ca_hi for e in new_events)

        if touches_train_or_calib:
            basis = (
                "新批次包含落入训练/校准时间窗口的事件 "
                f"(训练上界 {tr_hi}, 校准上界 {ca_hi}), 冻结模型会泄漏新信息"
            )
            result = timer.run(
                "full_retrain",
                lambda: run_training_core(
                    conn=conn,
                    all_events=all_events,
                    out_dir=out_dir,
                    batch_id=batch_id,
                    config=config,
                    run_id=run_id,
                    collector=collector,
                    timer=timer,
                    batch_size=batch_size,
                ),
            )
            result["incremental"] = {
                "path": "retrain",
                "decision_basis": [basis],
                "timing_seconds": timer.records,
            }
            _write_json(out_dir / "incremental_report.json", result["incremental"])
            return result

        # 窗口内预测 + 漂移检测, 决定快/慢路径
        train, _calib, _eval, _held = apply_existing_split(all_events, split_meta)
        drift_target = [e for e in new_events if e["ts"] > ca_hi]
        drift = detect_drift(
            baseline_events=train,
            target_events=drift_target or new_events,
            config=config,
        )
        if drift["drifted"]:
            basis = (
                "检测到分布漂移触发全量重训: "
                f"max_psi={drift['max_psi']:.4f} (阈值 {config.drift_psi_threshold}), "
                f"先验差异={drift['prior_abs_delta']:.4f} "
                f"(阈值 {config.drift_prior_threshold}), 原因={drift['reasons']}"
            )
            result = timer.run(
                "full_retrain",
                lambda: run_training_core(
                    conn=conn,
                    all_events=all_events,
                    out_dir=out_dir,
                    batch_id=batch_id,
                    config=config,
                    run_id=run_id,
                    collector=collector,
                    timer=timer,
                    batch_size=batch_size,
                ),
            )
            result["incremental"] = {
                "path": "retrain",
                "decision_basis": [basis],
                "drift_check": drift,
                "timing_seconds": timer.records,
            }
            _write_json(out_dir / "incremental_report.json", result["incremental"])
            return result

        return timer.run(
            "fast_path",
            lambda: _fast_path_report(
                conn=conn,
                all_events=all_events,
                new_events=new_events,
                artifacts=artifacts,
                config=config,
                out_dir=out_dir,
                batch_id=batch_id,
                run_id=run_id,
                collector=collector,
                timer=timer,
            ),
        )
    finally:
        conn.close()
