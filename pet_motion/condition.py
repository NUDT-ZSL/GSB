"""视觉外观条件与文本运动条件的确定性融合。

所有潜变量由输入内容与随机种子经 SHA-256 派生的确定性 RNG 生成，
不依赖全局随机状态，保证同输入同种子可复现。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

import numpy as np

from .text_parser import TextMotion
from .vision import Appearance

LATENT_DIM = 8


@dataclass(frozen=True)
class FusedCondition:
    seed: int
    visual_latent: np.ndarray
    text_latent: np.ndarray
    latent: np.ndarray
    visual_digest: str
    text_digest: str

    def summary(self) -> dict:
        return {
            "seed": self.seed,
            "latent_dim": LATENT_DIM,
            "visual_digest": self.visual_digest,
            "text_digest": self.text_digest,
            "visual_latent_head": np.round(self.visual_latent, 6).tolist(),
            "text_latent_head": np.round(self.text_latent, 6).tolist(),
            "fused_latent_head": np.round(self.latent, 6).tolist(),
            "fused_latent_norm": float(np.linalg.norm(self.latent)),
        }


def deterministic_rng(*parts: str) -> np.random.Generator:
    payload = "|".join(str(part) for part in parts).encode("utf-8")
    digest = hashlib.sha256(payload).digest()
    sub_seed = int.from_bytes(digest[:8], "little")
    return np.random.default_rng(sub_seed)


def fuse_conditions(
    appearance: Appearance,
    text_motion: TextMotion,
    seed: int,
) -> FusedCondition:
    visual_payload = _visual_payload(appearance)
    visual_digest = hashlib.sha256(visual_payload).hexdigest()
    text_digest = hashlib.sha256(text_motion.raw_text.encode("utf-8")).hexdigest()

    visual_rng = deterministic_rng("visual", visual_digest, str(seed))
    text_rng = deterministic_rng("text", text_digest, str(seed))
    visual_latent = visual_rng.normal(0.0, 1.0, size=LATENT_DIM)
    text_latent = text_rng.normal(0.0, 1.0, size=LATENT_DIM)
    fused = (visual_latent + text_latent) / np.sqrt(2.0)

    return FusedCondition(
        seed=int(seed),
        visual_latent=visual_latent,
        text_latent=text_latent,
        latent=fused,
        visual_digest=visual_digest,
        text_digest=text_digest,
    )


def _visual_payload(appearance: Appearance) -> bytes:
    np_bytes = (
        appearance.color_histogram.tobytes()
        + np.array(appearance.bbox, dtype=np.int32).tobytes()
        + np.array(appearance.main_color, dtype=np.uint8).tobytes()
        + np.array((appearance.width, appearance.height), dtype=np.int32).tobytes()
    )
    return np_bytes
