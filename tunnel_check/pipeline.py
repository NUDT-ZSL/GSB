"""评估流水线：校验 → 对齐 → 传递函数 → 逆滤波补偿 → 分频带指标 → 归因 → 入库。"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from . import attribution, db, dsp
from .config import Config

REASON_MISSING_CAPTURE = "MISSING_CAPTURE"
REASON_TOO_SHORT = "CAPTURE_TOO_SHORT"
REASON_RATE_MISMATCH = "SAMPLE_RATE_MISMATCH"
REASON_FRAME_MISMATCH = "FRAME_CONFIG_MISMATCH"


def _digest_bytes(*parts) -> str:
    h = hashlib.sha256()
    for part in parts:
        h.update(part if isinstance(part, bytes) else str(part).encode("utf-8"))
    return h.hexdigest()[:16]


def _validate(entry: dict, cfg: Config, samples: Path):
    """返回 (reason_code, reason_detail, capture_array 或 None)。"""
    if entry["sample_rate"] != cfg.sample_rate:
        return REASON_RATE_MISMATCH, f"清单采样率 {entry['sample_rate']} != 配置 {cfg.sample_rate}", None
    if entry["frame_length"] != cfg.frame_length or entry["frame_hop"] != cfg.frame_hop:
        return REASON_FRAME_MISMATCH, "清单帧长/帧移与配置不一致", None
    cap_path = samples / entry["capture_file"]
    if not cap_path.exists():
        return REASON_MISSING_CAPTURE, f"回采文件缺失: {entry['capture_file']}", None
    blob = np.load(cap_path)
    data = np.asarray(blob["data"], dtype=np.float64)
    rate = int(blob["sample_rate"])
    if rate != cfg.sample_rate:
        return REASON_RATE_MISMATCH, f"回采采样率 {rate} != 配置 {cfg.sample_rate}", None
    if len(data) < 2 * cfg.frame_length:
        return REASON_TOO_SHORT, f"回采长度 {len(data)} 不足两帧 {2 * cfg.frame_length}", None
    return None, None, data


def evaluate_terminal(send: np.ndarray, capture: np.ndarray, entry: dict, cfg: Config) -> dict:
    lag, conf, _second = dsp.xcorr_align(send, capture)
    lag_dev = abs(lag - int(entry["nominal_delay_samples"]))
    degraded = bool(lag_dev > cfg.max_lag_deviation_samples or conf < cfg.xcorr_conf_min)
    aligned = capture[lag:lag + len(send)]
    if len(aligned) < len(send):
        aligned = np.pad(aligned, (0, len(send) - len(aligned)))

    freqs = np.fft.rfftfreq(cfg.frame_length, 1.0 / cfg.sample_rate)
    h_est = dsp.transfer_function(send, aligned, cfg.frame_length, cfg.frame_hop)
    h_est = dsp.neutralize_out_of_sweep(h_est, freqs, cfg)
    resp_before = dsp.band_response_db(h_est, freqs, cfg.bands)
    resp_median = float(np.median(resp_before))
    tf_curve_db = [round(20.0 * float(np.log10(abs(v) + dsp.EPS)), 2) for v in h_est]

    g_imp, reg_eps = dsp.minphase_inverse(h_est, freqs, cfg)
    comp = dsp.apply_inverse(aligned, g_imp)
    h_after = dsp.transfer_function(send, comp, cfg.frame_length, cfg.frame_hop)
    h_after = dsp.neutralize_out_of_sweep(h_after, freqs, cfg)
    resp_after = dsp.band_response_db(h_after, freqs, cfg.bands)
    resp_after_median = float(np.median(resp_after))
    curve_after = 20.0 * np.log10(np.abs(h_after) + dsp.EPS)
    resp_after_dip = []
    for lo, hi in cfg.bands:
        mask = (freqs >= lo) & (freqs < hi)
        if mask.any():
            dip = float(np.median(curve_after[mask])) - float(np.min(curve_after[mask]))
        else:
            dip = 0.0
        resp_after_dip.append(round(dip, 2))

    notch_bands = [i for i in range(len(cfg.bands))
                   if (resp_before[i] - resp_median) < -cfg.notch_depth_db
                   and resp_after_dip[i] > cfg.residual_notch_db]

    snr, residual = dsp.band_snr_db(send, comp, cfg)
    thd, clip_band, clip_total = dsp.thd_and_clip_per_band(comp, aligned, cfg)
    aero = dsp.aero_transient_frames(aligned, cfg)
    crest = dsp.impulse_crest(residual)

    band_rows = []
    for i, (lo, hi) in enumerate(cfg.bands):
        flags = []
        if snr[i] < cfg.snr_min_db:
            flags.append("SNR_LOW")
        if thd[i] > cfg.thd_max:
            flags.append("THD_HIGH")
        if clip_band[i] > cfg.clip_ratio_max:
            flags.append("CLIP")
        if i in notch_bands:
            flags.append("NOTCH")
        if aero["wideband"]:
            flags.append("AERO_TRANSIENT")
        band_rows.append({"snr_db": round(snr[i], 2), "thd": round(thd[i], 4),
                          "clip_ratio": round(clip_band[i], 6),
                          "resp_before_db": round(resp_before[i], 2),
                          "resp_after_db": round(resp_after[i], 2),
                          "exceed_flags": flags})
    return {
        "status": "ok",
        "lag": int(lag), "lag_deviation": int(lag_dev),
        "xcorr_conf": round(conf, 4), "degraded": degraded,
        "reg_epsilon": reg_eps, "max_inverse_gain_db": cfg.max_inverse_gain_db,
        "resp_before_db": [round(v, 2) for v in resp_before],
        "resp_after_db": [round(v, 2) for v in resp_after],
        "resp_median_db": round(resp_median, 2),
        "resp_after_median_db": round(resp_after_median, 2),
        "resp_after_dip_db": resp_after_dip,
        "tf_curve_db": tf_curve_db,
        "notch_bands": notch_bands,
        "clip_ratio_total": round(clip_total, 6),
        "aero": aero, "impulse_crest": round(crest, 2),
        "band_rows": band_rows,
    }


def run_evaluation(samples_dir, db_path, shift_id: str, shift_time: str) -> dict:
    samples = Path(samples_dir)
    cfg = Config.load(samples / "config.json")
    manifest_doc = json.loads((samples / "terminals.json").read_text(encoding="utf-8"))
    send = np.load(samples / manifest_doc["send_file"])
    send_digest = _digest_bytes(send.tobytes())

    results, statuses = {}, []
    for entry in manifest_doc["terminals"]:
        tid = entry["terminal_id"]
        code, detail, capture = _validate(entry, cfg, samples)
        cap_path = samples / entry["capture_file"]
        cap_bytes = cap_path.read_bytes() if cap_path.exists() else b""
        digest = _digest_bytes(send_digest,
                               json.dumps(entry, sort_keys=True), cap_bytes)
        if code is not None:
            results[tid] = {"status": "not_evaluable", "reason_code": code,
                            "reason_detail": detail}
            statuses.append({"terminal_id": tid, "position_m": entry["position_m"],
                             "status": "not_evaluable", "reason_code": code,
                             "reason_detail": detail, "input_digest": digest})
            continue
        res = evaluate_terminal(send, capture, entry, cfg)
        results[tid] = res
        statuses.append({"terminal_id": tid, "position_m": entry["position_m"],
                         "status": "ok", "input_digest": digest})

    attrs = attribution.attribute(results, cfg)

    conn = db.connect(db_path)
    overall_digest = _digest_bytes(*sorted(s["input_digest"] for s in statuses))
    created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    run_id = db.create_run(conn, shift_id, shift_time, cfg, overall_digest, created_at)
    with conn:
        for status in statuses:
            prev = db.prev_digest(conn, status["terminal_id"], run_id)
            status["changed_since_prev"] = int(prev is not None and prev != status["input_digest"])
            db.insert_status(conn, run_id, status)
            tid = status["terminal_id"]
            res = results[tid]
            if res["status"] == "ok":
                db.insert_transfer(conn, run_id, tid, res)
                for i, band in enumerate(cfg.bands):
                    db.insert_metric(conn, run_id, tid, i, band, res["band_rows"][i])
            db.insert_attribution(conn, run_id, tid, attrs[tid])
    conn.close()
    return {"run_id": run_id, "config": cfg, "results": results,
            "attributions": attrs, "statuses": statuses}
