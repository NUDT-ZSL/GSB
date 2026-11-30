"""音色相似度评分。

对合成语音重新提取音色统计量，与参考片段的音色向量比较，按配置权重组合：
- 基频分布距离（中位数归一化 Hz 差）；
- 倒谱平均距离（L2 范数，按参考范数归一）；
- 谐噪比差异（dB，按尺度归一）。
三项距离经 exp(-x) 映射为 0~1 的组件分，加权求和；低于阈值给出回退建议。
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .voice import VoiceAnalyzer, VoiceVector
from .errors import ErrorCode


class SimilarityScorer:
    def __init__(self, config: dict[str, Any]):
        self.config = config
        sim = config["similarity"]
        self.threshold = sim["threshold"]
        self.weights = sim["weights"]
        self.f0_scale = sim["f0_scale_hz"]
        self.hnr_scale = sim["hnr_scale_db"]
        self.cep_scale = sim.get("cep_scale", 1.0)
        self.analyzer = VoiceAnalyzer(config)

    def score(self, pcm_int16: np.ndarray, reference: VoiceVector,
              source_name: str) -> dict[str, Any]:
        samples = pcm_int16.astype(np.float64) / 32768.0
        synthesized = self.analyzer.analyze_samples(
            samples, f"synth:{source_name}", self.config["sample_rate"]
        )
        f0_distance = abs(synthesized.f0_median - reference.f0_median) / self.f0_scale
        cep_distance = float(
            np.linalg.norm(synthesized.cepstrum_mean - reference.cepstrum_mean)
            / max(1e-8, self.cep_scale * np.linalg.norm(reference.cepstrum_mean))
        )
        hnr_distance = abs(synthesized.hnr_db - reference.hnr_db) / self.hnr_scale

        components = {
            "f0": math.exp(-f0_distance),
            "cep": math.exp(-cep_distance),
            "hnr": math.exp(-hnr_distance),
        }
        final_score = sum(
            components[key] * self.weights[key] for key in self.weights
        )
        passed = final_score >= self.threshold
        result = {
            "f0_distance": round(f0_distance, 6),
            "cep_distance": round(cep_distance, 6),
            "hnr_distance": round(hnr_distance, 6),
            "score": round(final_score, 6),
            "threshold": self.threshold,
            "passed": passed,
            "fallback_suggested": not passed,
            "trigger": {
                "score": round(final_score, 6),
                "threshold": self.threshold,
                "weights": self.weights,
                "components": {
                    key: round(value, 6) for key, value in components.items()
                },
            },
        }
        if not passed:
            result["trigger"]["code"] = ErrorCode.E3001_SIMILARITY_BELOW_THRESHOLD
            result["trigger"]["reason"] = "音色相似度低于阈值，建议回退默认音色"
        return result, synthesized
