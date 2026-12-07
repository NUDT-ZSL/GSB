"""Instruction-conditioned latent construction and guided generation."""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from typing import Any

import numpy as np

from . import config


def _sha(text: str) -> bytes:
    return hashlib.sha256(text.encode("utf-8")).digest()


def _stable_int(text: str) -> int:
    return int.from_bytes(_sha(text)[:8], "big")


def _rounded(value: float, ndigits: int = 10) -> float:
    out = round(float(value), ndigits)
    return 0.0 if out == -0.0 else out


def _array_checksum(array: np.ndarray) -> str:
    return hashlib.sha256(
        np.ascontiguousarray(array, dtype="<f8").tobytes()
    ).hexdigest()


@dataclass(frozen=True)
class InstructionInfo:
    text: str
    action: str
    action_literal: str
    keywords: tuple[str, ...]
    word_count: int
    keyword_hash: str
    instruction_hash: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "action": self.action,
            "action_literal": self.action_literal,
            "keywords": list(self.keywords),
            "word_count": self.word_count,
            "keyword_hash": self.keyword_hash,
            "instruction_hash": self.instruction_hash,
        }


@dataclass(frozen=True)
class ConditionLatent:
    frame_id: str
    frame_number: int
    values: np.ndarray
    dim: int
    step_count: int
    area_ratio: float
    mask_pixels: int
    instruction: InstructionInfo

    def as_dict(self) -> dict[str, Any]:
        return {
            "frame_id": self.frame_id,
            "frame_number": self.frame_number,
            "dim": self.dim,
            "step_count": self.step_count,
            "area_ratio": _rounded(self.area_ratio, 10),
            "mask_pixels": self.mask_pixels,
            "keyword_hash": self.instruction.keyword_hash,
            "instruction_hash": self.instruction.instruction_hash,
            "checksum": _array_checksum(self.values),
            "values": [_rounded(v) for v in self.values],
            "instruction": self.instruction.as_dict(),
        }


@dataclass(frozen=True)
class GenerationResult:
    latent: np.ndarray
    steps: int
    seed: int
    initial_checksum: str
    final_checksum: str
    final_residual: float
    log: list[dict[str, Any]]

    def as_log(self, condition: ConditionLatent) -> dict[str, Any]:
        return {
            "format": "tomato-timelapse-generation-log-v1",
            "frame_id": condition.frame_id,
            "frame_number": condition.frame_number,
            "seed": self.seed,
            "instruction_hash": condition.instruction.instruction_hash,
            "condition_checksum": _array_checksum(condition.values),
            "dim": int(condition.values.size),
            "steps": self.steps,
            "schedule": {
                "weight_start": self.log[0]["weight"] if self.log else 0.0,
                "weight_end": self.log[-1]["weight"] if self.log else 0.0,
                "noise_start": self.log[0]["noise_sigma"] if self.log else 0.0,
                "noise_end": self.log[-1]["noise_sigma"] if self.log else 0.0,
            },
            "initial_checksum": self.initial_checksum,
            "final_checksum": self.final_checksum,
            "final_residual": _rounded(self.final_residual),
            "step_log": self.log,
        }


def parse_instruction(text: str) -> InstructionInfo:
    normalized = " ".join(text.split())
    action, literal = config.detect_action(normalized)
    keywords = tuple(config.extract_keywords(normalized))
    if not keywords:
        keywords = ("condition",)
    keyword_hash = hashlib.sha256(
        "|".join(keywords).encode("utf-8")
    ).hexdigest()
    instruction_hash = hashlib.sha256(
        f"{action}|{keyword_hash}|{normalized}".encode("utf-8")
    ).hexdigest()
    return InstructionInfo(
        text=normalized,
        action=action,
        action_literal=literal,
        keywords=keywords,
        word_count=len(config.tokenize(normalized)),
        keyword_hash=keyword_hash,
        instruction_hash=instruction_hash,
    )


def latent_dim(keyword_hash: str, area_ratio: float) -> int:
    spread = _stable_int(keyword_hash) % config.LATENT_DIM_HASH_SPREAD
    area_part = int(round(max(0.0, area_ratio) * config.LATENT_DIM_AREA_GAIN))
    return int(config.LATENT_DIM_BASE + spread + area_part)


def generation_steps(word_count: int, area_ratio: float) -> int:
    steps = (
        config.GEN_STEP_BASE
        + int(word_count)
        + int(round(max(0.0, area_ratio) * config.GEN_STEP_AREA_GAIN))
    )
    return int(max(config.GEN_STEP_MIN, min(config.GEN_STEP_MAX, steps)))


def condition_latent(
    text: str,
    *,
    frame_id: str,
    frame_number: int,
    mask_pixels: int,
    image_pixels: int,
    seed: int,
) -> ConditionLatent:
    """Build a smooth, element-wise deterministic foreground condition."""

    if image_pixels <= 0:
        raise ValueError("image_pixels must be positive")
    info = parse_instruction(text)
    area_ratio = float(mask_pixels) / float(image_pixels)
    dim = latent_dim(info.keyword_hash, area_ratio)
    steps = generation_steps(info.word_count, area_ratio)
    values = np.empty(dim, dtype=np.float64)
    for k in range(dim):
        digest = _sha(
            f"{int(seed)}|{info.keyword_hash}|{info.action}|{k}"
        )
        a1 = (int.from_bytes(digest[:8], "big") / 2**64) * 2.0 * math.pi
        a2 = (int.from_bytes(digest[8:16], "big") / 2**64) * 2.0 * math.pi
        f1 = 0.035 + 0.055 * (
            int.from_bytes(digest[16:24], "big") / 2**64
        )
        f2 = 0.015 + 0.030 * (
            int.from_bytes(digest[24:32], "big") / 2**64
        )
        t = float(frame_number)
        scale = 0.88 + 0.12 * min(area_ratio * 20.0, 1.0)
        values[k] = scale * (
            0.72 * math.sin(a1 + f1 * t)
            + 0.28 * math.cos(a2 + f2 * t)
        )
    values = np.clip(values, -1.0, 1.0).astype(np.float64)
    return ConditionLatent(
        frame_id=frame_id,
        frame_number=frame_number,
        values=values,
        dim=dim,
        step_count=steps,
        area_ratio=area_ratio,
        mask_pixels=int(mask_pixels),
        instruction=info,
    )


def generate_latent(
    condition: ConditionLatent,
    *,
    seed: int,
    steps: int | None = None,
) -> GenerationResult:
    """Run the fixed-seed guided latent schedule and log every step."""

    total_steps = int(condition.step_count if steps is None else steps)
    if total_steps < 1:
        raise ValueError("steps must be >= 1")
    frame_seed = _stable_int(
        f"{int(seed)}|{condition.frame_id}|{condition.instruction.instruction_hash}"
    )
    rng = np.random.Generator(np.random.PCG64(np.random.SeedSequence(frame_seed)))
    z = rng.normal(0.0, 1.0, size=condition.values.size).astype(np.float64)
    initial_checksum = _array_checksum(z)
    log: list[dict[str, Any]] = []
    for s in range(1, total_steps + 1):
        u = 0.0 if total_steps == 1 else (s - 1) / (total_steps - 1)
        weight = _rounded(1.0 - 0.62 * u)
        sigma = _rounded(0.16 * (1.0 - u) ** 2)
        residual_before = float(np.linalg.norm(condition.values - z))
        noise = rng.normal(0.0, 1.0, size=z.size)
        guidance = weight * (condition.values - z)
        z = z + guidance + sigma * noise
        residual_after = float(np.linalg.norm(condition.values - z))
        log.append(
            {
                "step": s,
                "t": _rounded(u),
                "weight": weight,
                "noise_sigma": sigma,
                "residual_before": _rounded(residual_before),
                "guidance_norm": _rounded(float(np.linalg.norm(guidance))),
                "noise_norm": _rounded(float(np.linalg.norm(sigma * noise))),
                "residual_after": _rounded(residual_after),
                "latent_checksum": _array_checksum(z),
            }
        )
    final_residual = float(np.linalg.norm(condition.values - z))
    return GenerationResult(
        latent=z,
        steps=total_steps,
        seed=int(seed),
        initial_checksum=initial_checksum,
        final_checksum=_array_checksum(z),
        final_residual=_rounded(final_residual),
        log=log,
    )
