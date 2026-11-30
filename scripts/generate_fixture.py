#!/usr/bin/env python3
"""Generate the deterministic synthetic acceptance fixture."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "fixtures"
SEED = 20261130
HEIGHT = 48
WIDTH = 64

PALETTE = [
    [220, 50, 47],
    [245, 160, 45],
    [60, 190, 230],
    [36, 145, 83],
    [120, 110, 100],
    [150, 70, 190],
    [232, 232, 232],
]

CATEGORIES = {
    "schema_version": 1,
    "palette": PALETTE,
    "countable": [
        {
            "name": "athlete",
            "category_id": 1,
            "semantic_index": 0,
            "color_index": 0,
        },
        {
            "name": "head",
            "category_id": 2,
            "semantic_index": 1,
            "color_index": 1,
        },
        {
            "name": "hand",
            "category_id": 3,
            "semantic_index": 2,
            "color_index": 2,
        },
    ],
    "uncountable": [
        {
            "name": "mat",
            "category_id": 10,
            "semantic_index": 3,
            "color_index": 3,
        },
        {
            "name": "floor",
            "category_id": 11,
            "semantic_index": 4,
            "color_index": 4,
        },
        {
            "name": "apparatus",
            "category_id": 12,
            "semantic_index": 5,
            "color_index": 5,
        },
        {
            "name": "background",
            "category_id": 13,
            "semantic_index": 6,
            "color_index": 6,
        },
    ],
}

SEMANTIC_NAMES = [
    "athlete",
    "head",
    "hand",
    "mat",
    "floor",
    "apparatus",
    "background",
]


def ellipse(
    center_x: float,
    center_y: float,
    radius_x: float,
    radius_y: float,
) -> np.ndarray:
    yy, xx = np.ogrid[:HEIGHT, :WIDTH]
    return (
        ((xx - center_x) / radius_x) ** 2
        + ((yy - center_y) / radius_y) ** 2
        <= 1.0
    )


def rectangle(x0: int, y0: int, x1: int, y1: int) -> np.ndarray:
    mask = np.zeros((HEIGHT, WIDTH), dtype=bool)
    mask[y0:y1, x0:x1] = True
    return mask


def person(
    center_x: int,
    center_y: int,
    score: float,
    hand_score: float,
    hand_x: int,
    hand_y: int,
    prefix: str,
    paint_hand_semantic: bool,
) -> tuple[
    list[dict],
    list[tuple[str, np.ndarray, bool]],
    dict[str, float],
    dict[str, np.ndarray],
]:
    athlete_mask = ellipse(center_x, center_y, 11, 14)
    head_mask = ellipse(center_x - 2, center_y - 13, 4, 4)
    hand_mask = ellipse(hand_x, hand_y, 3, 3)
    records = [
        {
            "instance_id": f"{prefix}_athlete",
            "category": "athlete",
            "category_id": 1,
            "color_index": 0,
            "mask": f"{prefix}_athlete.png",
        },
        {
            "instance_id": f"{prefix}_head",
            "category": "head",
            "category_id": 2,
            "color_index": 1,
            "mask": f"{prefix}_head.png",
        },
        {
            "instance_id": f"{prefix}_hand",
            "category": "hand",
            "category_id": 3,
            "color_index": 2,
            "mask": f"{prefix}_hand.png",
        },
    ]
    semantic_masks = [
        ("athlete", athlete_mask, True),
        ("head", head_mask, True),
        ("hand", hand_mask, paint_hand_semantic),
    ]
    scores = {
        f"{prefix}_athlete": score,
        f"{prefix}_head": min(0.99, score + 0.04),
        f"{prefix}_hand": hand_score,
    }
    masks_by_id = {
        f"{prefix}_athlete": athlete_mask,
        f"{prefix}_head": head_mask,
        f"{prefix}_hand": hand_mask,
    }
    return records, semantic_masks, scores, masks_by_id


def frame_layout(
    frame_index: int,
) -> tuple[
    list[dict],
    list[tuple[str, np.ndarray, bool]],
    dict[str, float],
    dict[str, np.ndarray],
]:
    records: list[dict] = []
    semantic_masks: list[tuple[str, np.ndarray, bool]] = []
    scores: dict[str, float] = {}
    masks_by_id: dict[str, np.ndarray] = {}

    a_offsets = [0, 3, 6, 9]
    a_center = 23 + a_offsets[frame_index]
    a_records, a_semantic, a_scores, a_masks = person(
        center_x=a_center,
        center_y=24,
        score=0.95,
        hand_score=0.98,
        hand_x=11 + a_offsets[frame_index],
        hand_y=28,
        prefix="a",
        paint_hand_semantic=(frame_index % 2 == 0),
    )
    records.extend(a_records)
    semantic_masks.extend(a_semantic)
    scores.update(a_scores)
    masks_by_id.update(a_masks)

    if frame_index != 2:
        if frame_index == 0:
            b_center = 41
            b_hand_x = 55
        elif frame_index == 1:
            b_center = 38
            b_hand_x = 52
        else:
            b_center = 36
            b_hand_x = 51
        b_records, b_semantic, b_scores, b_masks = person(
            center_x=b_center,
            center_y=27,
            score=0.60,
            hand_score=0.45,
            hand_x=b_hand_x,
            hand_y=29,
            prefix="b",
            paint_hand_semantic=False,
        )
        records.extend(b_records)
        semantic_masks.extend(b_semantic)
        scores.update(b_scores)
        masks_by_id.update(b_masks)
    return records, semantic_masks, scores, masks_by_id


def base_semantic_labels(frame_index: int, sequence_id: str) -> np.ndarray:
    yy, xx = np.ogrid[:HEIGHT, :WIDTH]
    labels = np.full((HEIGHT, WIDTH), 3, dtype=np.int16)  # mat
    labels[yy[:, 0] >= 41, :] = 4  # floor
    labels[yy[:, 0] < 5, :] = 6  # background
    if sequence_id == "routine_a":
        labels[8:39, 52:62] = 5  # apparatus
    else:
        labels[5:38, 8:20] = 5
    return labels


def main() -> None:
    (FIXTURE / "images").mkdir(parents=True, exist_ok=True)
    (FIXTURE / "instances").mkdir(parents=True, exist_ok=True)
    (FIXTURE / "masks").mkdir(parents=True, exist_ok=True)
    (FIXTURE / "semantic").mkdir(parents=True, exist_ok=True)

    with (FIXTURE / "categories.json").open("w", encoding="utf-8") as handle:
        json.dump(CATEGORIES, handle, indent=2)
        handle.write("\n")

    frames = []
    routine_frames = [
        "routine_a_000",
        "routine_a_001",
        "routine_a_002",
        "routine_a_003",
    ]
    all_frames = [(frame_id, "routine_a", index) for index, frame_id in enumerate(routine_frames)]
    all_frames.append(("vault_b_000", "vault_b", 4))

    for frame_id, sequence_id, frame_index in all_frames:
        rng = np.random.default_rng(SEED + frame_index)
        if sequence_id == "routine_a":
            records, semantic_masks, scores, masks_by_id = frame_layout(frame_index)
            semantic_labels = base_semantic_labels(frame_index, sequence_id)
        else:
            records, semantic_masks, scores, masks_by_id = person(
                center_x=35,
                center_y=23,
                score=0.93,
                hand_score=0.47,
                hand_x=13,
                hand_y=26,
                prefix="c",
                paint_hand_semantic=False,
            )
            semantic_labels = base_semantic_labels(frame_index, sequence_id)

        for category_name, mask, paint in semantic_masks:
            if not paint:
                continue
            idx = SEMANTIC_NAMES.index(category_name)
            semantic_labels[mask] = idx

        probabilities = np.full(
            (HEIGHT, WIDTH, len(SEMANTIC_NAMES)), 0.012, dtype=np.float32
        )
        row_indices, column_indices = np.indices((HEIGHT, WIDTH))
        probabilities[row_indices, column_indices, semantic_labels] = 0.82
        probabilities += rng.uniform(
            0.0, 0.055, size=probabilities.shape
        ).astype(np.float32)
        probabilities /= probabilities.sum(axis=2, keepdims=True)
        if sequence_id == "routine_a" and frame_index in (1, 3):
            hand_mask = masks_by_id["a_hand"]
            probabilities[hand_mask, :] = 0.002
            probabilities[hand_mask, 2] = 0.49  # hand
            probabilities[hand_mask, 3] = 0.50  # mat wins argmax
        np.save(FIXTURE / "semantic" / f"{frame_id}.npy", probabilities)

        for record in records:
            mask_filename = record["mask"]
            mask_path = FIXTURE / "masks" / f"{frame_id}_{mask_filename}"
            Image.fromarray(
                (masks_by_id[record["instance_id"]].astype(np.uint8) * 255), mode="L"
            ).save(mask_path)
            record["mask"] = f"../masks/{frame_id}_{mask_filename}"

        with (FIXTURE / "instances" / f"{frame_id}.json").open(
            "w", encoding="utf-8"
        ) as handle:
            json.dump({"frame_id": frame_id, "instances": records}, handle, indent=2)
            handle.write("\n")
        with (FIXTURE / "instances" / f"{frame_id}_scores.json").open(
            "w", encoding="utf-8"
        ) as handle:
            json.dump(scores, handle, indent=2, sort_keys=True)
            handle.write("\n")

        image = np.zeros((HEIGHT, WIDTH, 3), dtype=np.float32)
        palette = np.asarray(PALETTE, dtype=np.float32)
        image[:] = palette[semantic_labels]
        texture = rng.normal(0.0, 7.0, size=image.shape)
        image = np.clip(image + texture, 0, 255).astype(np.uint8)
        Image.fromarray(image, mode="RGB").save(
            FIXTURE / "images" / f"{frame_id}.png"
        )
        frames.append(
            {
                "frame_id": frame_id,
                "sequence_id": sequence_id,
                "image": f"images/{frame_id}.png",
                "instances": f"instances/{frame_id}.json",
                "scores": f"instances/{frame_id}_scores.json",
                "semantic": f"semantic/{frame_id}.npy",
                "semantic_categories": SEMANTIC_NAMES,
            }
        )

    with (FIXTURE / "frames.json").open("w", encoding="utf-8") as handle:
        json.dump(
            {"schema_version": 1, "seed": SEED, "frames": frames},
            handle,
            indent=2,
        )
        handle.write("\n")


if __name__ == "__main__":
    main()
