"""逐帧音高显著性估计：谐波序列模板增强 + 半频/倍频混淆抑制。"""

from __future__ import annotations

import numpy as np

NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def midi_to_freq(midi: int) -> float:
    return 440.0 * 2.0 ** ((midi - 69) / 12.0)


def midi_to_name(midi: int) -> str:
    return f"{NOTE_NAMES[midi % 12]}{midi // 12 - 1}"


class SalienceEstimator:
    def __init__(self, cqt, cfg: dict):
        self.cqt = cqt
        self.midi_min = int(cfg["midi_min"])
        self.midi_max = int(cfg["midi_max"])
        self.n_harmonics = int(cfg["n_harmonics"])
        self.decay = float(cfg["harmonic_decay"])
        self.octave_suppression = float(cfg["octave_suppression"])
        self.peak_rel_threshold = float(cfg["peak_rel_threshold"])
        self.min_match_score = float(cfg["min_match_score"])
        self.pitches = np.arange(self.midi_min, self.midi_max + 1)
        self.f0s = midi_to_freq(self.pitches)
        self.harm_weights = self.decay ** np.arange(self.n_harmonics)
        # 每个候选基频各谐波对应的连续频点位置
        harmonics = np.arange(1, self.n_harmonics + 1)
        freqs = self.f0s[:, None] * harmonics[None, :]
        with np.errstate(divide="ignore"):
            self.positions = np.log2(freqs / cqt.fmin) * cqt.bins_per_octave
        self.valid = (self.positions >= 0) & (self.positions <= cqt.n_bins - 1)
        self.bin_index = np.arange(cqt.n_bins)

    def spectrum_at(self, spectrum: np.ndarray, positions: np.ndarray) -> np.ndarray:
        pos = np.clip(positions, 0.0, self.cqt.n_bins - 1.0)
        return np.interp(pos, self.bin_index, spectrum)

    def raw_salience(self, spectrum: np.ndarray) -> np.ndarray:
        """对每个候选基频按谐波次数加权叠加对应频点能量。"""
        mags = np.interp(np.clip(self.positions, 0.0, self.cqt.n_bins - 1.0),
                         self.bin_index, spectrum)
        weights = self.harm_weights[None, :] * self.valid
        return (mags * weights).sum(axis=1)

    def harmonic_match(self, spectrum: np.ndarray) -> np.ndarray:
        """谐波匹配得分：模板中能量明显高于本底噪声的谐波权重占比。"""
        floor = np.median(spectrum) * 3.0 + 1e-12
        mags = np.interp(np.clip(self.positions, 0.0, self.cqt.n_bins - 1.0),
                         self.bin_index, spectrum)
        weights = self.harm_weights[None, :] * self.valid
        present = (mags > floor).astype(np.float64) * weights
        denom = weights.sum(axis=1)
        denom[denom == 0] = 1.0
        return present.sum(axis=1) / denom

    def suppress_octave_confusion(self, salience: np.ndarray) -> np.ndarray:
        """半频/倍频混淆抑制：候选音高若其低八度或高八度同样显著，
        则按比例扣减（八度同响的真实声部因两侧对称扣减仍可保留）。"""
        beta = self.octave_suppression
        adjusted = salience.copy()
        n = len(salience)
        for i in range(n):
            neighbor = 0.0
            if i - 12 >= 0:
                neighbor = max(neighbor, salience[i - 12])
            if i + 12 < n:
                neighbor = max(neighbor, salience[i + 12])
            adjusted[i] = max(0.0, salience[i] - beta * neighbor)
        return adjusted

    def frame_candidates(self, spectrum: np.ndarray):
        """返回 (显著性序列, 谐波匹配得分序列, 候选音高列表)。

        候选音高: dict(midi, name, salience, match)。
        """
        raw = self.raw_salience(spectrum)
        match = self.harmonic_match(spectrum)
        adjusted = self.suppress_octave_confusion(raw)
        candidates = []
        smax = adjusted.max() if adjusted.size else 0.0
        if smax > 0:
            floor = 1.5 * float(np.median(adjusted))
            threshold = max(self.peak_rel_threshold * smax, floor, 1e-9)
            for i, midi in enumerate(self.pitches):
                val = adjusted[i]
                if val < threshold:
                    continue
                if i > 0 and adjusted[i - 1] > val:
                    continue
                if i < len(adjusted) - 1 and adjusted[i + 1] > val:
                    continue
                if match[i] < self.min_match_score:
                    continue
                candidates.append({
                    "midi": int(midi),
                    "name": midi_to_name(int(midi)),
                    "salience": float(val),
                    "match": float(match[i]),
                })
        return adjusted, match, candidates
