"""验收测试: 用人工构造日志核对三类核心输出, 并覆盖关键错误码与增量路径。

直接运行: python3 tests/acceptance_test.py
断言失败会以非零码退出, 便于 CI / 人工验收。
"""

from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rec_pipeline.config import Config
from rec_pipeline.errors import ErrorCode, PipelineError
from rec_pipeline.pipeline import run_full_pipeline
from rec_pipeline.sample_data import generate_sample_log
from rec_pipeline.incremental import run_incremental


PASS = "[PASS]"
FAIL = "[FAIL]"
failures: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    print(f"{PASS if condition else FAIL} {name} {detail}")
    if not condition:
        failures.append(f"{name} {detail}")


def main() -> int:
    work = Path(tempfile.mkdtemp(prefix="rec-acceptance-"))
    log = generate_sample_log(work / "sample.jsonl", n=1200, seed=11, inject_errors=True)
    cfg = Config.load(Path(__file__).resolve().parent.parent / "config" / "pipeline.json")

    result = run_full_pipeline(
        log_path=log,
        db_path=work / "events.db",
        out_dir=work / "out",
        batch_id="batch-base",
        config=cfg,
    )

    # ---------- 1. 切分无时间泄漏 ----------
    sm = result["split"]
    no_leak = sm["train_ts_range"][1] < sm["calib_ts_range"][0] <= sm["calib_ts_range"][1] < sm["eval_ts_range"][0]
    check("时间序列切分无泄漏 (训练最大ts < 校准最小ts < 评估最小ts)", no_leak, str(sm["train_ts_range"]))

    # ---------- 2. 先验还原 ----------
    s = result["sampling_prior_restoration"]
    # 期望口径: 逐类目期望重加权先验与原始先验严格一致
    cat_ok = all(c["prior_restored"] for c in s["per_category"].values())
    check("逐类目重加权期望先验与全量先验一致", cat_ok)
    # 观测口径: 抽样后加权先验在合理误差内逼近原始先验
    check(
        "重加权观测先验逼近全量点击先验 (|diff|<0.03)",
        s["prior_abs_diff_observed"] < 0.03,
        f"raw={s['raw_click_prior']:.4f} weighted={s['weighted_click_prior_observed']:.4f}",
    )
    check(
        "采样统计仅来自训练段",
        s["estimation_scope"].startswith("仅训练段"),
    )

    # ---------- 3. 校准单调性与 Brier ----------
    cb = result["ctr_calibration"]["brier"]
    check("PAV 输出单调非降", result["ctr_calibration"]["monotonic"])
    check(
        "校准集 Brier 不升高 (PAV 数学保证)",
        cb["calib_improved_or_equal"],
        f"{cb['calib_before']:.4f} -> {cb['calib_after']:.4f}",
    )
    check(
        "独立评估集校准后 Brier 下降",
        cb["eval_after"] < cb["eval_before"],
        f"{cb['eval_before']:.4f} -> {cb['eval_after']:.4f}",
    )
    # 对照表存在且长度等于评估样本
    table = json.loads((work / "out" / "calibration_comparison.json").read_text())
    check(
        "校准前后概率对照表覆盖全部评估样本",
        len(table) == sm["sizes"]["eval"],
        f"table={len(table)} eval={sm['sizes']['eval']}",
    )
    check(
        "对照表每行含 raw/calibrated/label",
        all({"raw_prob", "calibrated_prob", "label"} <= set(r) for r in table),
    )

    # ---------- 4. 分群 ECE 报告 ----------
    groups = result["grouped_reports"]
    dims = {g["dimension"] for g in groups}
    check(
        "覆盖用户新老/类目/推荐位三类分层",
        {"user_segment", "category", "position"} <= dims,
        str(sorted(dims)),
    )
    check(
        "每个分群含样本量/ECE/漂移标记",
        all(
            "n_eval" in g and "ece" in g and "drift_flag" in g
            and g["n_eval"] > 0 and 0.0 <= g["ece"] <= 1.0
            for g in groups
        ),
    )
    check(
        "漂移标记依据评估-训练先验差异阈值",
        all(
            g["drift_flag"] == (g["prior_abs_delta"] > g["drift_threshold"])
            for g in groups
        ),
    )

    # ---------- 5. AUC / NDCG / 阈值 ----------
    m = result["metrics"]
    check("评估段 AUC 在 [0,1]", 0.0 <= m["ctr_auc_calibrated"] <= 1.0, f"auc={m['ctr_auc_calibrated']:.4f}")
    check("NDCG@k 使用配置 k", m["ndcg_at_k"]["k"] == cfg.ndcg_k)
    tiers = result["tier_recommendation"]
    ranges = cfg.tier_share_ranges
    share_ok = all(
        ranges[t][0] <= tiers["shares"][t] <= ranges[t][1] for t in ("high", "mid", "low")
    )
    mono = (
        tiers["expected_ctr"]["high"]
        > tiers["expected_ctr"]["mid"]
        > tiers["expected_ctr"]["low"]
    )
    check("三档样本占比均在配置区间", tiers["feasible"] and share_ok, str(tiers["shares"]))
    check("三档期望点击收益单调", tiers["feasible"] and mono, str(tiers["expected_ctr"]))

    # ---------- 6. 逐请求交付概率 ----------
    preds = [json.loads(line) for line in (work / "out" / "predictions_eval.jsonl").open()]
    check(
        "逐请求输出 CTR 原始/校准概率",
        len(preds) == sm["sizes"]["eval"]
        and all(0 <= p["ctr_raw"] <= 1 and 0 <= p["ctr_calibrated"] <= 1 for p in preds),
    )

    # ---------- 7. 坏记录隔离与错误码 ----------
    q = json.loads((work / "out" / "quarantine.json").read_text())
    codes = {row["code"] for row in q}
    expected = {
        ErrorCode.E_BAD_TIMESTAMP,
        ErrorCode.E_FUTURE_TIMESTAMP,
        ErrorCode.E_DUPLICATE_KEY,
        ErrorCode.E_MISSING_FEATURE,
        ErrorCode.E_BAD_RECORD,
    }
    check("五类坏记录全部被隔离并带原因", expected <= codes, str(sorted(codes)))
    check(
        "结果 JSON 含错误统计",
        result["ingest"]["quarantined_this_batch"]["total"] == len(q),
        str(result["ingest"]["quarantined_this_batch"]),
    )

    # ---------- 8. CVR 缺失观测标注 ----------
    check(
        "CVR 缺失转化观测被单独统计",
        result["cvr_model"]["missing_conv_observation"] >= 0
        and "missing_request_ids" in result["cvr_model"],
    )

    # ---------- 9. 增量快速路径 ----------
    inc_fast_log = work / "inc_fast.jsonl"
    _write_in_window_batch(inc_fast_log, work, drift=False)
    fast = run_incremental(
        log_path=inc_fast_log,
        db_path=work / "events.db",
        out_dir=work / "out",
        batch_id="batch-fast",
        config=cfg,
    )
    check(
        "无漂移增量走快速路径且模型冻结",
        fast.get("path") == "fast" and "full_retrain" not in fast["timing_seconds"],
        str(fast.get("path")),
    )
    check("快速路径输出依据与耗时", bool(fast.get("decision_basis")) and bool(fast.get("timing_seconds")))

    # ---------- 10. 增量漂移全量重训路径 ----------
    inc_drift_log = work / "inc_drift.jsonl"
    _write_in_window_batch(inc_drift_log, work, drift=True)
    retrain = run_incremental(
        log_path=inc_drift_log,
        db_path=work / "events.db",
        out_dir=work / "out",
        batch_id="batch-drift",
        config=cfg,
    )
    inc_meta = retrain.get("incremental", {})
    check(
        "漂移增量触发全量重训",
        inc_meta.get("path") == "retrain" and "full_retrain" in inc_meta["timing_seconds"],
        str(inc_meta.get("path")),
    )

    # ---------- 11. 错误码: 空日志 / 缺列 / 坏时间戳 ----------
    empty = work / "empty.jsonl"
    empty.write_text("\n")
    try:
        run_full_pipeline(log_path=empty, db_path=work / "e1.db", out_dir=work / "o1",
                          batch_id="b", config=cfg)
        check("空日志抛 E_EMPTY_LOG", False)
    except PipelineError as err:
        check("空日志抛 E_EMPTY_LOG", err.code == ErrorCode.E_EMPTY_LOG, err.code)

    badcol = work / "badcol.jsonl"
    badcol.write_text(json.dumps({"request_id": "x", "ts": 1}) + "\n")
    try:
        run_full_pipeline(log_path=badcol, db_path=work / "e2.db", out_dir=work / "o2",
                          batch_id="b", config=cfg)
        check("整体缺列抛 E_MISSING_COLUMN", False)
    except PipelineError as err:
        check("整体缺列抛 E_MISSING_COLUMN", err.code == ErrorCode.E_MISSING_COLUMN, err.code)

    # ---------- 12. CVR 样本不足错误码 ----------
    tiny = work / "tiny.jsonl"
    _write_tiny_log(tiny)
    tiny_cfg = Config(cvr_min_samples=10 ** 6, now_ts=cfg.now_ts)
    tiny_res = run_full_pipeline(
        log_path=tiny, db_path=work / "e3.db", out_dir=work / "o3",
        batch_id="b", config=tiny_cfg,
    )
    check(
        "CVR 样本不足记录 E_CVR_TOO_FEW 并跳过 CVR",
        ErrorCode.E_CVR_TOO_FEW in tiny_res["ingest"]["quarantined_this_batch"]["counts"],
        str(tiny_res["ingest"]["quarantined_this_batch"]["counts"]),
    )

    # ---------- 13. SQLite 持久化可复用 ----------
    conn = sqlite3.connect(work / "events.db")
    keys = {r[0] for r in conn.execute("SELECT key FROM run_meta")}
    conn.close()
    check(
        "切分边界/模型/校准器工件已持久化",
        {"split_meta", "ctr_model", "ctr_calibrator", "sampling_stats"} <= keys,
        str(sorted(keys)),
    )

    print("\n" + ("全部验收通过" if not failures else f"{len(failures)} 项失败"))
    return 0 if not failures else 1


def _write_in_window_batch(path: Path, work: Path, *, drift: bool) -> None:
    """复用增量生成脚本的逻辑, 生成落在评估窗口内的批次。"""

    conn = sqlite3.connect(work / "events.db")
    split_meta = json.loads(
        conn.execute("SELECT value_json FROM run_meta WHERE key='split_meta'").fetchone()[0]
    )
    conn.close()
    start_ts = split_meta["eval_ts_range"][0] + 3600
    script = (
        Path(__file__).resolve().parent.parent
        / "scripts"
        / "make_incremental_batch.py"
    )
    import subprocess

    cmd = [
        sys.executable, str(script), str(path),
        "--n", "200" if not drift else "150",
        "--seed", "55" if not drift else "456",
        "--start-ts", str(start_ts),
    ]
    if drift:
        cmd.append("--drift")
    cmd += ["--id-prefix", "fastinc" if not drift else "driftinc"]
    subprocess.run(cmd, check=True, capture_output=True, text=True)


def _write_tiny_log(path: Path) -> None:
    rng_seed = 3
    import numpy as np

    rng = np.random.default_rng(rng_seed)
    rows = []
    base = 1_760_000_000
    for i in range(120):
        f = rng.normal(size=4)
        clicked = int(rng.random() < 0.3)
        rows.append(
            json.dumps(
                {
                    "request_id": f"t-{i:04d}",
                    "ts": base + i * 3600,
                    "user_id": f"u-{i % 10}",
                    "user_segment": "new" if i % 2 else "old",
                    "category": ["math", "english"][i % 2],
                    "position": "feed_card",
                    "clicked": clicked,
                    "converted": 0,
                    "conv_observed": 1,
                    "feat_quality": float(f[0]),
                    "feat_match": float(f[1]),
                    "feat_recency": float(f[2]),
                    "feat_price": float(f[3]),
                }
            )
        )
    path.write_text("\n".join(rows) + "\n")


if __name__ == "__main__":
    sys.exit(main())
