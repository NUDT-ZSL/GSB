"""异常归因：区分设备故障 / 环境干扰 / 共模模式，并给出置信依据。"""
from __future__ import annotations

CONCLUSION_NORMAL = "NORMAL"
CONCLUSION_DEVICE = "DEVICE_FAULT"
CONCLUSION_ENV = "ENV_INTERFERENCE"
CONCLUSION_COMMON = "COMMON_MODE"
CONCLUSION_NOT_EVAL = "NOT_EVALUABLE"

ACTIONS = {
    CONCLUSION_NORMAL: "正常巡检",
    CONCLUSION_DEVICE: "派单检修",
    CONCLUSION_ENV: "暂缓处理",
    CONCLUSION_COMMON: "暂缓处理并复核共性来源",
    CONCLUSION_NOT_EVAL: "补齐数据后重评",
}


def _band_label(cfg, idx) -> str:
    lo, hi = cfg.bands[idx]
    return f"{lo:.0f}-{hi:.0f}Hz"


def attribute(results: dict, cfg) -> dict:
    """results: {terminal_id: 评估结果}；返回 {terminal_id: 归因结论}。"""
    notch_map = {}
    for tid, res in results.items():
        if res.get("status") != "ok":
            continue
        for band_idx in res.get("notch_bands", []):
            notch_map.setdefault(band_idx, []).append(tid)

    out = {}
    for tid, res in results.items():
        if res.get("status") != "ok":
            out[tid] = {
                "conclusion": CONCLUSION_NOT_EVAL,
                "confidence": 1.0,
                "action": ACTIONS[CONCLUSION_NOT_EVAL],
                "reasons": [f"不可评估: {res.get('reason_code')} {res.get('reason_detail', '')}".strip()],
            }
            continue
        reasons, device, env, common = [], [], [], []
        # 削波：触顶样本占比越限（传感器松动）
        clip_ratio = res.get("clip_ratio_total", 0.0)
        if clip_ratio > cfg.clip_ratio_max:
            device.append(f"削波触顶占比 {clip_ratio:.4f} 超阈值 {cfg.clip_ratio_max}")
        # 频响凹陷：补偿后仍残余 → 候选线路异常；多终端同频带一致 → 共模
        for band_idx in res.get("notch_bands", []):
            peers = notch_map.get(band_idx, [])
            label = _band_label(cfg, band_idx)
            depth = res["resp_before_db"][band_idx] - res["resp_median_db"]
            resid = res.get("resp_after_dip_db", [0.0] * len(cfg.bands))[band_idx]
            if len(peers) >= cfg.common_mode_min_terminals:
                common.append(f"频带 {label} 凹陷 {depth:.1f}dB 与 {len(peers)} 台终端一致（共模）")
            else:
                device.append(f"频带 {label} 孤立凹陷 {depth:.1f}dB，补偿后残余 {resid:.1f}dB")
        # 脉冲干扰优先于气动噪声：稀疏强脉冲也会触发宽频帧，但残差峰因数显著更高
        aero = res.get("aero", {})
        if res.get("impulse_crest", 0.0) > cfg.impulse_crest_min:
            env.append(f"残差峰因数 {res['impulse_crest']:.1f} 超阈值 {cfg.impulse_crest_min}，符合脉冲干扰")
        elif aero.get("wideband"):
            env.append(f"宽频瞬时能量抬升 {aero['frames']} 帧（持续 {aero['span_s']:.2f}s），符合气动噪声特征")
        # 时延降级提示
        if res.get("degraded"):
            reasons.append(f"时延定位偏差 {res['lag_deviation']} 采样超半帧或置信度不足，结论降级")

        if device:
            conclusion = CONCLUSION_DEVICE
            reasons = device + (["叠加环境特征: " + r for r in env] if env else []) + reasons
            confidence = min(0.99, 0.6 + 0.1 * len(device))
        elif common:
            conclusion = CONCLUSION_COMMON
            reasons = common + env + reasons
            confidence = 0.7
        elif env:
            conclusion = CONCLUSION_ENV
            reasons = env + reasons
            confidence = 0.8
        else:
            conclusion = CONCLUSION_NORMAL
            reasons = reasons or ["各频带指标均在阈值内"]
            confidence = 0.9 if not res.get("degraded") else 0.5
        if res.get("degraded") and conclusion in (CONCLUSION_DEVICE, CONCLUSION_ENV, CONCLUSION_COMMON):
            confidence = min(confidence, 0.5)
        out[tid] = {
            "conclusion": conclusion,
            "confidence": round(confidence, 2),
            "action": ACTIONS[conclusion] + ("（时延降级，建议复测）" if res.get("degraded") else ""),
            "reasons": reasons,
        }
    return out
