"""全量训练/校准/评估编排, 并将工件持久化到 SQLite 供增量路径复用。"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from . import db as dbmod
from .calibrate import brier_score, calibration_report, fit_pav
from .config import Config
from .drift import detect_drift
from .errors import ErrorCode, ErrorCollector, PipelineError
from .ingest import load_jsonl
from .metrics import auc_rank, grouped_report, ndcg_at_k
from .model import LogisticModel, build_feature_matrix, fit_ctr, fit_cvr
from .sampling import stratified_negative_sample
from .split import time_split
from .thresholds import recommend_tiers


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Timer:
    def __init__(self) -> None:
        self.records: dict[str, float] = {}

    def run(self, name: str, fn):
        start = time.perf_counter()
        out = fn()
        self.records[name] = round(time.perf_counter() - start, 6)
        return out

    def merge(self, other: "Timer") -> None:
        for k, v in other.records.items():
            self.records[f"{k}"] = v


def _write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=_json_default),
        encoding="utf-8",
    )


def _json_default(obj):
    if isinstance(obj, (np.floating, np.integer)):
        return obj.item()
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    if isinstance(obj, float) and (obj != obj):
        return None
    raise TypeError(f"不可序列化: {type(obj)}")


def ingest_batch(
    *,
    log_path: str | Path,
    db_path: str | Path,
    batch_id: str,
    config: Config | None = None,
    run_id: str | None = None,
    collector: ErrorCollector | None = None,
) -> tuple:
    """载入一批 JSONL, 坏记录隔离, 有效事件入库。返回 (conn, all_events, collector)。"""

    config = config or Config()
    collector = collector or ErrorCollector()
    run_id = run_id or f"run-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}"
    timer = Timer()

    conn = dbmod.connect(db_path)
    existing = {
        r["request_id"]
        for r in conn.execute("SELECT request_id FROM events").fetchall()
    }
    events, quarantined, collector = timer.run(
        "ingest",
        lambda: load_jsonl(
            log_path,
            config,
            batch_id=batch_id,
            created_run=run_id,
            existing_ids=existing,
            collector=collector,
        ),
    )
    if quarantined:
        timer.run(
            "persist_quarantine",
            lambda: dbmod.insert_quarantine(conn, quarantined),
        )
    if not events and not existing:
        conn.commit()
        conn.close()
        raise PipelineError(ErrorCode.E_EMPTY_LOG, "全部记录被隔离, 无有效事件")
    if events:
        timer.run("persist_events", lambda: dbmod.insert_events(conn, events))
    conn.commit()
    all_events = timer.run("fetch_events", lambda: dbmod.fetch_events(conn))
    return conn, all_events, collector, timer, run_id, len(events)


def run_training_core(
    *,
    conn,
    all_events: list[dict],
    out_dir: str | Path,
    batch_id: str,
    config: Config,
    run_id: str,
    collector: ErrorCollector,
    timer: Timer | None = None,
    batch_size: int | None = None,
) -> dict:
    """切分 -> 采样 -> CTR/CVR -> 校准 -> 指标 -> 阈值 -> 落盘与工件持久化。"""

    out_dir = Path(out_dir)
    timer = timer or Timer()
    split = timer.run("split", lambda: time_split(all_events, config))
    train, calib, eval_events = split.train, split.calib, split.eval_
    if len(calib) < config.calib_min_samples:
        raise PipelineError(
            ErrorCode.E_SPLIT_TOO_SMALL,
            f"校准集仅 {len(calib)} 条, 低于下限 {config.calib_min_samples}",
        )

    # ---- 仅训练段估计采样率与先验 ----
    sampling = timer.run(
        "negative_sampling", lambda: stratified_negative_sample(train, config)
    )

    # ---- CTR 模型 (负采样重加权) ----
    ctr_model, _train_raw, _ = timer.run(
        "fit_ctr",
        lambda: fit_ctr(train, sampling.indices, sampling.weights, config),
    )

    # ---- CVR 模型 (仅点击样本, 缺失转化单独标注) ----
    cvr_model, cvr_train_usable, cvr_info = timer.run(
        "fit_cvr", lambda: fit_cvr(train, config)
    )
    if cvr_info.get("skipped"):
        collector.add(
            ErrorCode.E_CVR_TOO_FEW,
            "CVR 可用样本不足, 本次跳过 CVR 建模与校准",
            raw=cvr_info,
        )

    x_calib = build_feature_matrix(calib, config.feature_columns)
    x_eval = build_feature_matrix(eval_events, config.feature_columns)
    calib_ctr_raw = ctr_model.predict_proba(x_calib)
    eval_ctr_raw = ctr_model.predict_proba(x_eval)
    calib_y = np.array([e["clicked"] for e in calib], dtype=float)
    eval_y = np.array([e["clicked"] for e in eval_events], dtype=float)

    # ---- 独立校准集 PAV ----
    ctr_calib_report = timer.run(
        "calibrate_ctr",
        lambda: calibration_report(
            calib_raw=calib_ctr_raw,
            calib_y=calib_y,
            eval_raw=eval_ctr_raw,
            eval_y=eval_y,
            n_bins=config.ece_bins,
        ),
    )
    ctr_calibrator = ctr_calib_report.pop("calibrator")
    eval_ctr_cal = ctr_calibrator.predict(eval_ctr_raw)

    # ---- CVR 校准 (可选) ----
    cvr_block = None
    cvr_calibrator = None
    eval_cvr_raw = None
    eval_cvr_cal = None
    if cvr_model is not None:
        cvr_calib_events = [e for e in calib if e["clicked"] == 1 and e["conv_observed"]]
        cvr_eval_events = [e for e in eval_events if e["clicked"] == 1 and e["conv_observed"]]
        if (
            len(cvr_calib_events) >= config.calib_min_samples
            and len({e["converted"] for e in cvr_calib_events}) == 2
        ):
            cvr_cal_raw = cvr_model.predict_proba(
                build_feature_matrix(cvr_calib_events, config.feature_columns)
            )
            cvr_cal_y = np.array(
                [e["converted"] for e in cvr_calib_events], dtype=float
            )
            cvr_calibrator = fit_pav(cvr_cal_raw, cvr_cal_y)
            eval_cvr_raw = cvr_model.predict_proba(
                build_feature_matrix(cvr_eval_events, config.feature_columns)
            )
            eval_cvr_cal = cvr_calibrator.predict(eval_cvr_raw)
            cvr_eval_y = np.array(
                [e["converted"] for e in cvr_eval_events], dtype=float
            )
            cvr_block = {
                "calib_brier_before": brier_score(cvr_cal_y, cvr_cal_raw),
                "calib_brier_after": brier_score(
                    cvr_cal_y, cvr_calibrator.predict(cvr_cal_raw)
                ),
                "eval_brier_before": brier_score(cvr_eval_y, eval_cvr_raw),
                "eval_brier_after": brier_score(cvr_eval_y, eval_cvr_cal),
                "eval_auc": auc_rank(cvr_eval_y, eval_cvr_cal),
                "n_calib_clicked": len(cvr_calib_events),
                "n_eval_clicked": len(cvr_eval_events),
            }
        else:
            collector.add(
                ErrorCode.E_CVR_TOO_FEW,
                "校准段点击样本不足或单一类别, CVR 仅交付原始概率",
                raw={"n_calib_clicked": len(cvr_calib_events)},
            )

    # ---- 排序与分层指标 ----
    ctr_auc_raw = timer.run(
        "auc", lambda: auc_rank(eval_y, eval_ctr_raw)
    )
    ctr_auc_cal = auc_rank(eval_y, eval_ctr_cal)
    ndcg = timer.run(
        "ndcg",
        lambda: ndcg_at_k(eval_events, eval_ctr_cal, config.ndcg_k),
    )
    groups = timer.run(
        "grouped_ece",
        lambda: grouped_report(
            train_events=train,
            eval_events=eval_events,
            eval_probs=eval_ctr_cal,
            dimensions=[
                ("user_segment", "user_segment"),
                ("category", "category"),
                ("position", "position"),
            ],
            n_bins=config.ece_bins,
            prior_drift_threshold=config.drift_prior_threshold,
        ),
    )
    tiers = timer.run(
        "thresholds", lambda: recommend_tiers(eval_ctr_cal, config)
    )

    # ---- 逐请求交付概率 ----
    predictions = []
    cvr_eval_events = [
        e for e in eval_events if e["clicked"] == 1 and e["conv_observed"]
    ]
    cvr_lookup: dict[str, dict] = {}
    if eval_cvr_raw is not None and eval_cvr_cal is not None:
        for ev, raw, cal in zip(
            cvr_eval_events, eval_cvr_raw, eval_cvr_cal
        ):
            cvr_lookup[ev["request_id"]] = {
                "cvr_raw": float(raw),
                "cvr_calibrated": float(cal),
            }
    for ev, raw, cal in zip(eval_events, eval_ctr_raw, eval_ctr_cal):
        row = {
            "request_id": ev["request_id"],
            "ts": ev["ts"],
            "user_id": ev["user_id"],
            "user_segment": ev["user_segment"],
            "category": ev["category"],
            "position": ev["position"],
            "clicked": ev["clicked"],
            "ctr_raw": float(raw),
            "ctr_calibrated": float(cal),
        }
        if ev["request_id"] in cvr_lookup:
            row.update(cvr_lookup[ev["request_id"]])
        elif ev["clicked"] == 1 and not ev["conv_observed"]:
            row["cvr_note"] = "转化观测缺失, 不输出 CVR"
        predictions.append(row)

    drift_overview = timer.run(
        "drift_overview",
        lambda: detect_drift(
            baseline_events=train, target_events=eval_events, config=config
        ),
    )

    result = {
        "status": "ok",
        "run_id": run_id,
        "batch_id": batch_id,
        "generated_at": _utc_now(),
        "config": config.to_dict(),
        "timing_seconds": timer.records,
        "ingest": {
            "n_loaded_this_batch": (
                batch_size if batch_size is not None else len(all_events)
            ),
            "n_total_in_db": len(all_events),
            "quarantined_this_batch": collector.summary(),
        },
        "split": split.meta,
        "sampling_prior_restoration": sampling.stats,
        "ctr_model": {
            "feature_columns": ctr_model.feature_columns,
            "beta": ctr_model.beta.tolist(),
            "train_loss": ctr_model.train_loss,
            "n_iter": ctr_model.n_iter,
        },
        "cvr_model": cvr_info,
        "ctr_calibration": {
            k: v for k, v in ctr_calib_report.items()
            if k != "comparison_table"
        },
        "cvr_calibration": cvr_block,
        "metrics": {
            "ctr_auc_raw": ctr_auc_raw,
            "ctr_auc_calibrated": ctr_auc_cal,
            "ndcg_at_k": ndcg,
            "eval_brier_raw": brier_score(eval_y, eval_ctr_raw),
            "eval_brier_calibrated": brier_score(eval_y, eval_ctr_cal),
        },
        "grouped_reports": groups,
        "tier_recommendation": tiers,
        "drift_overview": drift_overview,
    }

    # ---- 持久化工件, 供增量路径复用同一划分/模型 ----
    artifacts = {
        "split_meta": split.meta,
        "ctr_model": ctr_model.to_artifact(),
        "ctr_calibrator": ctr_calibrator.to_artifact(),
        "sampling_stats": sampling.stats,
        "config": config.to_dict(),
        "last_run": {
            "run_id": run_id,
            "generated_at": result["generated_at"],
            "timing_seconds": timer.records,
        },
    }
    if cvr_model is not None:
        artifacts["cvr_model"] = cvr_model.to_artifact()
    if cvr_block is not None:
        artifacts["cvr_calibrator"] = cvr_calibrator.to_artifact()  # type: ignore[union-attr]
    for key, value in artifacts.items():
        dbmod.upsert_meta(conn, key, value, result["generated_at"])
    conn.commit()

    _write_json(out_dir / "result.json", result)
    _write_json(out_dir / "quarantine.json", dbmod.fetch_quarantine(conn))
    with (out_dir / "predictions_eval.jsonl").open("w", encoding="utf-8") as fh:
        for row in predictions:
            fh.write(json.dumps(row, ensure_ascii=False, default=_json_default) + "\n")
    # 对照表单独落盘, 保持 result.json 精简
    _write_json(
        out_dir / "calibration_comparison.json",
        ctr_calib_report["comparison_table"],
    )
    return result


def run_full_pipeline(
    *,
    log_path: str | Path,
    db_path: str | Path,
    out_dir: str | Path,
    batch_id: str,
    config: Config | None = None,
    run_id: str | None = None,
    collector: ErrorCollector | None = None,
) -> dict:
    config = config or Config()
    conn, all_events, collector, timer, run_id, batch_size = ingest_batch(
        log_path=log_path,
        db_path=db_path,
        batch_id=batch_id,
        config=config,
        run_id=run_id,
        collector=collector,
    )
    try:
        return run_training_core(
            conn=conn,
            all_events=all_events,
            out_dir=out_dir,
            batch_id=batch_id,
            config=config,
            run_id=run_id,
            collector=collector,
            timer=timer,
            batch_size=batch_size,
        )
    finally:
        conn.close()
