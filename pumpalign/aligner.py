"""变体感知的逐字词强制对齐器（最终主流程）。

全部基于音频与术语表，不读取任何生成时刻真值：
1. 前端：80 Hz 高通去除泵体低频轰鸣；24 维 log-mel（分块 FFT，低内存）；
   逐帧谱形归一化（去频带均值 + L2），对响度/信道与残余轰鸣鲁棒；
2. 全局对齐：转写 token 的全部术语变体展开为 C/N/O 三态音节链，与词间
   SIL/FILL（长停顿、句中插入口令等额外语音）并行间隙态组成左到右 HMM，
   在 40 ms 粗网格上做帧同步最小代价 Viterbi，得到词序、变体选择与
   全局一致的粗起止跨度（天然避免回跳到相邻句子）；
3. 边界定稿：在粗边界 ±80 ms 窗内用起音包络/能量底噪做保守的 10 ms
   级吸附，并强制单调不重叠；
4. 置信度：融合 Viterbi 路径代价、起音强度、窗口信噪比与时长合理性；
   高代价/低置信/掩蔽关键词写入低置信原因，供复核清单补听。
"""
from __future__ import annotations

import resource
import time
from dataclasses import dataclass

import numpy as np

from . import audio, phonology
from .glossary import Glossary, Token, tokenize_transcript, content_coverage

KEYWORD_TYPE = {"井段号": "井段号", "出口压力": "出口压力数值", "异常事件": "异常事件"}
INF = 1e18


@dataclass
class AlignConfig:
    grid_step: int = 4
    advance_penalty: float = 0.002
    fill_cost: float = 0.03
    conf_tau: float = 0.62
    cost_hi: float = 0.026
    cost_fail: float = 0.08
    snr_lo: float = 3.0
    onset_lo_kw: float = 0.12
    onset_lo: float = 0.08
    onset_snap_min: float = 0.18
    min_token_s: float = 0.08


def _cost_vector(z: np.ndarray, pz: np.ndarray, fill_mask: np.ndarray,
                 fill_cost: float) -> np.ndarray:
    z2 = float((z * z).sum())
    p2 = (pz * pz).sum(axis=1)
    costs = np.maximum(z2 + p2 - 2.0 * (pz @ z), 0.0) / max(z.shape[0], 1)
    costs[fill_mask] = fill_cost
    return costs.astype(np.float64)


def _snap_edges(rs: int, re_: int, onset: np.ndarray, rms: np.ndarray,
                rms_floor: float, t_frames: int, cfg: AlignConfig) -> tuple[int, int]:
    fs, fe = rs, re_
    w0_lo, w0_hi = max(0, rs - 8), min(t_frames, rs + 12)
    if w0_hi > w0_lo:
        local = onset[w0_lo:w0_hi]
        k = int(local.argmax())
        if float(local[k]) >= cfg.onset_snap_min:
            cand_fs = w0_lo + k
            if abs(cand_fs - rs) <= 10:
                fs = cand_fs
    w1_lo, w1_hi = max(0, re_ - 12), min(t_frames - 1, re_ + 6)
    if w1_hi > w1_lo:
        window_rms = rms[w1_lo:w1_hi]
        loud = np.where(window_rms > rms_floor * 1.7)[0]
        if len(loud):
            cand_fe = w1_lo + int(loud[-1]) + 1
            if -12 <= cand_fe - re_ <= 8:
                fe = min(t_frames, cand_fe)
    return fs, fe


def align_audio(x: np.ndarray, sr: int, tokens: list[Token], glossary: Glossary,
                config: AlignConfig | None = None, transcript_text: str = "",
                debug: bool = False) -> dict:
    cfg = config or AlignConfig()
    hop_s = audio.HOP / audio.SR

    x_hp = audio.highpass(x, sr, cutoff=80.0, order=2)
    feat = audio.mel_features(x_hp, sr=sr)
    z = audio.shape_normalize(feat)
    onset = audio.onset_envelope(feat)
    rms = audio.frame_rms(x_hp, hop=audio.HOP, win=audio.WIN)
    t_frames = len(feat)

    quiet_count = max(t_frames // 10, 1)
    quiet_idx = np.argsort(rms)[:quiet_count]
    quiet_proto = z[quiet_idx].mean(axis=0).astype(np.float32)
    quiet_proto /= max(float(np.linalg.norm(quiet_proto)), 1e-6)
    rms_floor = float(np.median(np.sort(rms)[:quiet_count]))

    proto_raw: list[np.ndarray | None] = []
    kind: list[int] = []
    tok_of: list[int] = []
    var_of: list[int] = []
    preds: list[list[tuple[int, float]]] = []

    def add_state(proto, state_kind, tok=-1, var=-1) -> int:
        idx = len(proto_raw)
        proto_raw.append(proto)
        kind.append(state_kind)
        tok_of.append(tok)
        var_of.append(var)
        preds.append([])
        return idx

    head_sil = add_state(quiet_proto, 1)
    gap_sil = [add_state(quiet_proto, 1) for _ in range(max(len(tokens) - 1, 0))]
    gap_fill = [add_state(None, 2) for _ in range(max(len(tokens) - 1, 0))]
    tail_sil = add_state(quiet_proto, 1)

    chains: list[list[list[int]]] = []
    for i, tok in enumerate(tokens):
        token_chains: list[list[int]] = []
        for v, reading in enumerate(tok.readings):
            _tfeat, protos = phonology.canonical_template(reading.pinyin)
            token_chains.append([add_state(p, 0, tok=i, var=v) for p in protos])
        chains.append(token_chains)

    n_states = len(proto_raw)
    if n_states >= 32000:
        raise RuntimeError(f"state count {n_states} exceeds int16 backpointer limit")
    pz = np.zeros((n_states, audio.N_MELS), dtype=np.float32)
    fill_mask = np.zeros(n_states, dtype=bool)
    for s, proto in enumerate(proto_raw):
        if kind[s] == 2:
            fill_mask[s] = True
        else:
            pz[s] = proto

    for s in range(n_states):
        preds[s].append((s, 0.0))
    for i, token_chains in enumerate(chains):
        for chain in token_chains:
            for k, s in enumerate(chain):
                if k > 0:
                    preds[s].append((chain[k - 1], cfg.advance_penalty))
                else:
                    sources = []
                    if i == 0:
                        sources.append(head_sil)
                    else:
                        sources.append(gap_sil[i - 1])
                        sources.append(gap_fill[i - 1])
                        sources.extend(prev_chain[-1] for prev_chain in chains[i - 1])
                    preds[s].extend((src, 0.0) for src in sources)
        if i < len(tokens) - 1:
            gs, gf = gap_sil[i], gap_fill[i]
            for chain in token_chains:
                preds[gs].append((chain[-1], 0.0))
                preds[gf].append((chain[-1], 0.0))
        else:
            for chain in token_chains:
                preds[tail_sil].append((chain[-1], 0.0))

    k_max = max(len(p) for p in preds)
    pred_idx = np.zeros((n_states, k_max), dtype=np.int64)
    pred_tr = np.full((n_states, k_max), INF, dtype=np.float64)
    for s, plist in enumerate(preds):
        for k, (src, tr) in enumerate(plist[:k_max]):
            pred_idx[s, k] = src
            pred_tr[s, k] = tr

    grid_idx = np.arange(0, t_frames, cfg.grid_step, dtype=np.int64)
    tg = len(grid_idx)
    dp = np.full(n_states, INF, dtype=np.float64)
    c0 = _cost_vector(z[grid_idx[0]], pz, fill_mask, cfg.fill_cost)
    init_states = [head_sil] + [ch[0] for ch in chains[0]] if tokens else [head_sil]
    for s in init_states:
        dp[s] = c0[s]

    bp = np.full((tg, n_states), -1, dtype=np.int16)
    for gi in range(1, tg):
        cost_t = _cost_vector(z[int(grid_idx[gi])], pz, fill_mask, cfg.fill_cost)
        cand = dp[pred_idx] + pred_tr
        best_k = cand.argmin(axis=1)
        row_idx = np.arange(n_states)
        best_prev = pred_idx[row_idx, best_k]
        bp[gi] = best_prev.astype(np.int16)
        dp = cost_t + cand[row_idx, best_k]

    terminal = [tail_sil] + [ch[-1] for ch in chains[-1]] if tokens else [tail_sil]
    s_end = int(terminal[int(np.argmin(dp[terminal]))])
    path_g = np.zeros(tg, dtype=np.int32)
    s_cur = s_end
    for gi in range(tg - 1, -1, -1):
        path_g[gi] = s_cur
        if gi > 0:
            s_cur = int(bp[gi, s_cur])

    tok_of_arr = np.asarray(tok_of, dtype=np.int32)
    var_of_arr = np.asarray(var_of, dtype=np.int32)
    path_token = tok_of_arr[path_g]

    rows: list[dict] = []
    for i, tok in enumerate(tokens):
        gframes = np.where(path_token == i)[0]
        if len(gframes) == 0:
            rs, re_ = 0, t_frames
            chosen_v = 0
            path_cost = 0.0
        else:
            gr_min, gr_max = int(gframes.min()), int(gframes.max())
            rs = gr_min * cfg.grid_step
            re_ = min(t_frames, (gr_max + 1) * cfg.grid_step)
            vframes = var_of_arr[path_g[gframes]]
            vals, counts = np.unique(vframes[vframes >= 0], return_counts=True)
            chosen_v = int(vals[counts.argmax()]) if len(vals) else 0
            costs = [float(_cost_vector(
                z[int(grid_idx[int(g)])], pz, fill_mask, cfg.fill_cost)[int(path_g[int(g)])])
                for g in gframes]
            path_cost = float(np.mean(costs)) if costs else 0.0

        chosen_reading = tok.readings[min(chosen_v, len(tok.readings) - 1)]
        fs, fe = _snap_edges(rs, re_, onset, rms, rms_floor, t_frames, cfg)

        min_frames = max(int(cfg.min_token_s / hop_s), 6)
        if fe - fs < min_frames:
            center = (fs + fe) // 2
            fs = max(0, center - min_frames // 2)
            fe = min(t_frames, fs + min_frames)
            fs = max(0, fe - min_frames)

        start_s = round(fs * hop_s, 4)
        end_s = round(fe * hop_s, 4)
        dur_s = round(end_s - start_s, 4)

        a0 = int(start_s * sr)
        a1 = max(int(end_s * sr), a0 + int(0.05 * sr))
        token_rms = float(np.sqrt(np.mean(x_hp[a0:a1].astype(np.float64) ** 2)) + 1e-12)
        snr_db = float(20.0 * np.log10(token_rms / (rms_floor + 1e-12) + 1e-9))
        onset_strength = float(onset[fs:min(t_frames, fs + 12)].max()) if fs < t_frames else 0.0

        n_syl = max(len(chosen_reading.syllables), 1)
        expected_s = n_syl * 0.20
        dur_ratio = dur_s / expected_s
        dur_score = float(np.clip(1.0 - abs(np.log(max(dur_ratio, 0.3))) / np.log(2.2), 0, 1))
        cost_score = float(np.clip(1.0 - (path_cost - 0.008) / 0.030, 0, 1))
        onset_score = float(np.clip(onset_strength / 0.45, 0, 1))
        snr_score = float(np.clip((snr_db - 2.0) / 10.0, 0, 1))
        confidence = round(float(
            0.50 * cost_score + 0.20 * onset_score + 0.15 * snr_score
            + 0.15 * dur_score), 3)

        reasons: list[str] = []
        if path_cost > cfg.cost_hi:
            reasons.append("对齐代价偏高")
        if snr_db < cfg.snr_lo:
            reasons.append("泵体轰鸣低信噪比")
        onset_thr = cfg.onset_lo_kw if tok.is_keyword else cfg.onset_lo
        if onset_strength < onset_thr:
            reasons.append("词头起音被掩盖")
        if dur_score < 0.4:
            reasons.append("字词时长异常")

        status = "ok"
        if path_cost > cfg.cost_fail or end_s <= start_s:
            status = "failed"
            reasons.append("对齐失败")
        low_conf = (status == "failed" or confidence < cfg.conf_tau
                    or path_cost > cfg.cost_hi or snr_db < cfg.snr_lo)
        if tok.is_keyword and onset_strength < cfg.onset_lo_kw and path_cost > 0.02:
            low_conf = True
            if "关键词词头掩蔽" not in reasons:
                reasons.append("关键词词头掩蔽")
        if not low_conf:
            reasons = []

        rows.append({
            "index": tok.index,
            "sentence_id": tok.sentence_id,
            "surface": tok.surface,
            "canonical": tok.canonical,
            "char_start": tok.start,
            "char_end": tok.end,
            "spoken_variant": chosen_reading.label,
            "pinyin": chosen_reading.pinyin,
            "start_s": start_s,
            "end_s": end_s,
            "duration_s": dur_s,
            "cost": round(float(path_cost), 4),
            "cost_viterbi": round(float(path_cost), 4),
            "variant_costs": [],
            "confidence": confidence,
            "status": status if not low_conf else ("failed" if status == "failed" else "low_conf"),
            "keyword_group": tok.keyword_group or "",
            "keyword_type": KEYWORD_TYPE.get(tok.keyword_group, "") if tok.keyword_group else "",
            "is_keyword": bool(tok.is_keyword),
            "low_conf": bool(low_conf),
            "reasons": reasons,
            "snr_db": round(snr_db, 2),
            "onset_strength": round(onset_strength, 3),
            "variant_margin": 0.0,
            "dur_ratio": round(float(dur_ratio), 2),
            "boundary_source": "viterbi_grid+edge_snap",
        })

    for i in range(1, len(rows)):
        prev_end = rows[i - 1]["end_s"]
        if rows[i]["start_s"] < prev_end:
            mid = round((prev_end + rows[i]["start_s"]) / 2, 4)
            rows[i - 1]["end_s"] = mid
            rows[i - 1]["duration_s"] = round(mid - rows[i - 1]["start_s"], 4)
            rows[i]["start_s"] = mid
            rows[i]["duration_s"] = round(rows[i]["end_s"] - mid, 4)

    coverage_check = content_coverage(transcript_text, tokens) if transcript_text else {
        "tokens": len(tokens), "complete": True}
    out = {"rows": rows, "n_frames": t_frames, "n_grid": tg, "n_states": n_states,
           "coverage_check": coverage_check}
    if debug:
        out["path_g"] = path_g
        out["rough"] = [(0, 0)] * len(tokens)
    return out


def align_file(audio_path, transcript_path, glossary: Glossary,
               config: AlignConfig | None = None) -> dict:
    """对齐单个录音文件与其转写稿，返回可序列化结果与性能数据。"""
    wall_start = time.perf_counter()
    x, sr = audio.load_wav(audio_path)
    with open(transcript_path, "r", encoding="utf-8") as fh:
        text = fh.read()
    tokens = tokenize_transcript(text, glossary)
    result = align_audio(x, sr, tokens, glossary, config, transcript_text=text)
    wall_s = time.perf_counter() - wall_start
    peak_rss_kib = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    duration_s = len(x) / sr
    result["perf"] = {
        "wall_s": round(wall_s, 3),
        "duration_s": round(duration_s, 3),
        "ratio": round(wall_s / max(duration_s, 1e-6), 4),
        "peak_rss_mib": round(peak_rss_kib / 1024.0, 1),
        "sr": sr,
        "samples": len(x),
    }
    result["audio_path"] = str(audio_path)
    result["transcript_path"] = str(transcript_path)
    result["transcript_text"] = text
    return result
