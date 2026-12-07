"""Single-frame edit path shared by full runs and range regeneration."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .appearance import AppearanceResult, synthesize_appearance
from .composite import CompositeResult, composite_frame
from .latent import (
    ConditionLatent,
    GenerationResult,
    condition_latent,
    generate_latent,
)
from .io import round_floats_nested


@dataclass(frozen=True)
class EditedFrame:
    condition: ConditionLatent
    generation: GenerationResult
    appearance: AppearanceResult
    composite: CompositeResult
    instruction_text: str


def step_log_payload(edited: EditedFrame, mask_sha256: str) -> dict:
    payload = edited.generation.as_log(edited.condition)
    payload["instruction"] = edited.condition.instruction.as_dict()
    payload["mask_sha256"] = mask_sha256
    payload["mask_pixels"] = edited.condition.mask_pixels
    payload["step_count"] = edited.generation.steps
    return round_floats_nested(payload, 8)


def produce_edit(
    frame: np.ndarray,
    mask: np.ndarray,
    instruction_text: str,
    *,
    frame_id: str,
    frame_number: int,
    seed: int,
    band: int,
) -> EditedFrame:
    mask_bool = np.asarray(mask, dtype=bool)
    condition = condition_latent(
        instruction_text,
        frame_id=frame_id,
        frame_number=frame_number,
        mask_pixels=int(np.count_nonzero(mask_bool)),
        image_pixels=int(mask_bool.size),
        seed=seed,
    )
    generation = generate_latent(condition, seed=seed)
    appearance = synthesize_appearance(
        frame,
        mask_bool,
        generation.latent,
        condition.instruction.action,
    )
    composite = composite_frame(
        frame,
        appearance.object_full,
        mask_bool,
        band=band,
    )
    return EditedFrame(
        condition=condition,
        generation=generation,
        appearance=appearance,
        composite=composite,
        instruction_text=instruction_text,
    )
