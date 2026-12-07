"""Deterministic synthetic observations with embedded ground truth."""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any


DEFAULT_CLASSES = [
    "Coleoptera",
    "Diptera",
    "Hemiptera",
    "Hymenoptera",
    "Lepidoptera",
    "Orthoptera",
]

DEFAULT_ANNOTATORS = ["vol_alpha", "vol_beta", "vol_gamma", "vol_delta"]

HISTORY_SEED = {
    "vol_alpha": {
        "reviewed_boxes": 84,
        "matched_boxes": 77,
        "accepted_as_baseline": 15,
        "isolated_boxes": 2,
    },
    "vol_beta": {
        "reviewed_boxes": 68,
        "matched_boxes": 60,
        "accepted_as_baseline": 8,
        "isolated_boxes": 5,
    },
    "vol_gamma": {
        "reviewed_boxes": 45,
        "matched_boxes": 30,
        "accepted_as_baseline": 2,
        "isolated_boxes": 10,
    },
    "vol_delta": {
        "reviewed_boxes": 6,
        "matched_boxes": 4,
        "accepted_as_baseline": 0,
        "isolated_boxes": 2,
    },
}

CLASS_COLORS = {
    "Coleoptera": (88, 57, 39),
    "Diptera": (55, 92, 72),
    "Hemiptera": (104, 73, 122),
    "Hymenoptera": (171, 122, 41),
    "Lepidoptera": (40, 103, 143),
    "Orthoptera": (73, 128, 60),
}


def _write_json(path: Path, payload: Any) -> None:
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def _write_svg(
    path: Path,
    width: float,
    height: float,
    color: tuple[int, int, int],
    seed: int,
) -> None:
    """Write a deterministic same-size placeholder image for the synthetic batch."""

    path.parent.mkdir(parents=True, exist_ok=True)
    offset = seed % 17
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:g}" '
        f'height="{height:g}" viewBox="0 0 100 100">\n'
        f'  <rect width="100" height="100" fill="rgb({color[0]},{color[1]},{color[2]})"/>\n'
        f'  <ellipse cx="{50 + offset}" cy="{52 - offset}" rx="18" ry="11" '
        f'fill="rgba(20,20,20,0.35)" stroke="rgba(250,250,220,0.8)" stroke-width="1.5"/>\n'
        f'  <line x1="{32 + offset}" y1="58" x2="{68 + offset}" y2="42" '
        f'stroke="rgba(20,20,20,0.5)" stroke-width="2"/>\n'
        f"</svg>\n"
    )
    path.write_text(svg, encoding="utf-8")


def _clamp_box(
    x1: float, y1: float, x2: float, y2: float, width: float, height: float
) -> tuple[float, float, float, float]:
    x1 = max(0.0, min(x1, width - 2.0))
    y1 = max(0.0, min(y1, height - 2.0))
    x2 = max(x1 + 2.0, min(x2, width))
    y2 = max(y1 + 2.0, min(y2, height))
    return round(x1, 4), round(y1, 4), round(x2, 4), round(y2, 4)


def _make_truth_box(
    photo_id: str,
    index: int,
    image_width: float,
    image_height: float,
    center_x: float,
    center_y: float,
    box_width_ratio: float,
    box_height_ratio: float,
    label: str,
) -> dict[str, Any]:
    half_width = box_width_ratio * image_width / 2.0
    half_height = box_height_ratio * image_height / 2.0
    x1, y1, x2, y2 = _clamp_box(
        center_x * image_width - half_width,
        center_y * image_height - half_height,
        center_x * image_width + half_width,
        center_y * image_height + half_height,
        image_width,
        image_height,
    )
    return {
        "truth_box_id": f"T{photo_id}-{index:02d}",
        "label": label,
        "x1": x1,
        "y1": y1,
        "x2": x2,
        "y2": y2,
    }


def _box_iou(first: dict[str, Any], second: dict[str, Any]) -> float:
    left = max(first["x1"], second["x1"])
    top = max(first["y1"], second["y1"])
    right = min(first["x2"], second["x2"])
    bottom = min(first["y2"], second["y2"])
    intersection = max(0.0, right - left) * max(0.0, bottom - top)
    first_area = (first["x2"] - first["x1"]) * (first["y2"] - first["y1"])
    second_area = (second["x2"] - second["x1"]) * (second["y2"] - second["y1"])
    union = first_area + second_area - intersection
    return intersection / union if union > 0 else 0.0


def _jitter(
    truth_box: dict[str, Any],
    image_width: float,
    image_height: float,
    rng: random.Random,
) -> tuple[float, float, float, float]:
    translation_x = rng.uniform(-0.012, 0.012) * image_width
    translation_y = rng.uniform(-0.012, 0.012) * image_height
    scale_x = rng.uniform(0.985, 1.015)
    scale_y = rng.uniform(0.985, 1.015)
    center_x = (
        truth_box["x1"] + truth_box["x2"]
    ) / 2.0 + translation_x
    center_y = (
        truth_box["y1"] + truth_box["y2"]
    ) / 2.0 + translation_y
    width = (truth_box["x2"] - truth_box["x1"]) * scale_x
    height = (truth_box["y2"] - truth_box["y1"]) * scale_y
    return _clamp_box(
        center_x - width / 2.0,
        center_y - height / 2.0,
        center_x + width / 2.0,
        center_y + height / 2.0,
        image_width,
        image_height,
    )


def generate_synthetic_dataset(
    output_dir: str | Path,
    seed: int = 20261208,
    photo_count: int = 24,
    inject_invalid: bool = True,
) -> dict[str, Any]:
    """Generate a complete batch and return its embedded truth document."""

    if photo_count < 10:
        raise ValueError("photo_count must be >= 10 for all synthetic branches")
    root = Path(output_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    images_dir = root / "images"
    images_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    batch_id = f"synthetic-insects-{seed}"
    photo_ids = [f"P{index:03d}" for index in range(1, photo_count + 1)]
    systematic_indices = [2, min(9, photo_count - 6), min(16, photo_count - 4)]
    systematic_indices = sorted(set(systematic_indices))
    systematic_photo_ids = [photo_ids[index] for index in systematic_indices]
    single_photo_id = photo_ids[-1]
    three_annotator_photo_ids = {
        photo_ids[min(5, photo_count - 2)],
        photo_ids[min(13, photo_count - 3)],
    }
    typo_indices = [min(4, photo_count - 7), min(12, photo_count - 5)]
    typo_photo_ids = [
        photo_ids[index]
        for index in typo_indices
        if photo_ids[index] not in systematic_photo_ids and photo_ids[index] != single_photo_id
    ]
    missing_indices = [min(6, photo_count - 6), min(14, photo_count - 4)]
    missing_photo_ids = [
        photo_ids[index]
        for index in missing_indices
        if photo_ids[index] not in systematic_photo_ids and photo_ids[index] != single_photo_id
    ]
    if len(typo_photo_ids) < 2:
        for photo_id in photo_ids:
            if photo_id not in systematic_photo_ids and photo_id != single_photo_id:
                typo_photo_ids.append(photo_id)
            if len(typo_photo_ids) >= 2:
                break
    if len(missing_photo_ids) < 1:
        for photo_id in photo_ids:
            if photo_id not in systematic_photo_ids and photo_id != single_photo_id:
                missing_photo_ids.append(photo_id)
                break

    photos: list[dict[str, Any]] = []
    annotations_records: list[dict[str, Any]] = []
    truth_photos: dict[str, Any] = {}
    box_truth_refs: dict[str, Any] = {}
    truth_boxes_by_photo: dict[str, list[dict[str, Any]]] = {}
    box_counters: dict[tuple[str, str], int] = {}
    systematic_truth: list[dict[str, Any]] = []
    isolated_typos: list[dict[str, Any]] = []
    omitted_detections: list[dict[str, Any]] = []

    for photo_index, photo_id in enumerate(photo_ids):
        image_width = float(rng.choice([960, 1024, 1200, 1280, 1440]))
        image_height = float(rng.choice([640, 720, 768, 800, 960]))
        selected_annotators = list(DEFAULT_ANNOTATORS)
        if photo_id in three_annotator_photo_ids:
            selected_annotators = DEFAULT_ANNOTATORS[:3]
        if photo_id == single_photo_id:
            selected_annotators = ["vol_alpha"]
        elif photo_index % 7 != 3:
            selected_annotators = [
                annotator_id
                for annotator_id in selected_annotators
                if annotator_id != "vol_delta"
            ]

        truth_boxes: list[dict[str, Any]] = []
        if photo_id in systematic_photo_ids:
            systematic_position = (0.72, 0.34)
            truth_box = _make_truth_box(
                photo_id,
                1,
                image_width,
                image_height,
                systematic_position[0],
                systematic_position[1],
                0.15,
                0.20,
                "Coleoptera",
            )
            truth_boxes.append(truth_box)
        object_count = 1 if rng.random() < 0.65 else 2
        for object_index in range(object_count):
            for _attempt in range(40):
                center_x = rng.uniform(0.20, 0.80)
                center_y = rng.uniform(0.20, 0.80)
                box_width_ratio = rng.uniform(0.10, 0.20)
                box_height_ratio = rng.uniform(0.12, 0.24)
                label = rng.choice(DEFAULT_CLASSES)
                candidate = _make_truth_box(
                    photo_id,
                    len(truth_boxes) + 1,
                    image_width,
                    image_height,
                    center_x,
                    center_y,
                    box_width_ratio,
                    box_height_ratio,
                    label,
                )
                if any(
                    _box_iou(candidate, existing) >= 0.08
                    for existing in truth_boxes
                ):
                    continue
                if photo_id in systematic_photo_ids:
                    candidate_center_x = (
                        candidate["x1"] + candidate["x2"]
                    ) / 2.0 / image_width
                    candidate_center_y = (
                        candidate["y1"] + candidate["y2"]
                    ) / 2.0 / image_height
                    if (
                        abs(candidate_center_x - systematic_position[0]) < 0.16
                        and abs(candidate_center_y - systematic_position[1]) < 0.18
                    ):
                        continue
                truth_boxes.append(candidate)
                break
        truth_boxes_by_photo[photo_id] = truth_boxes

        appearance: dict[str, float]
        if photo_id in systematic_photo_ids:
            appearance = {
                "Coleoptera": 0.36,
                "Hemiptera": 0.33,
                "Diptera": 0.13,
                "Hymenoptera": 0.08,
                "Lepidoptera": 0.06,
                "Orthoptera": 0.04,
            }
        elif photo_id == single_photo_id:
            appearance = {
                "Coleoptera": 0.25,
                "Diptera": 0.22,
                "Hemiptera": 0.20,
                "Hymenoptera": 0.15,
                "Lepidoptera": 0.10,
                "Orthoptera": 0.08,
            }
        else:
            true_label = truth_boxes[0]["label"]
            appearance = {label: 0.016 for label in DEFAULT_CLASSES}
            appearance[true_label] = 0.92
            remainder = 0.08
            other_labels = [label for label in DEFAULT_CLASSES if label != true_label]
            for label in other_labels:
                appearance[label] = remainder / len(other_labels)
        photos.append(
            {
                "photo_id": photo_id,
                "batch_id": batch_id,
                "image_path": f"images/{photo_id}.svg",
                "width": image_width,
                "height": image_height,
                "captured_at": f"2026-06-{1 + photo_index % 28:02d}T0{6 + photo_index % 12}:00:00+08:00",
                "appearance_probabilities": appearance,
                "appearance_uncertainty": round(
                    (0.46 if photo_id in systematic_photo_ids else (
                        0.55 if photo_id == single_photo_id else 0.18)
                    ),
                    6,
                ),
            }
        )
        color_label = truth_boxes[0]["label"] if truth_boxes else "Coleoptera"
        _write_svg(
            images_dir / f"{photo_id}.svg",
            image_width,
            image_height,
            CLASS_COLORS[color_label],
            seed + photo_index,
        )

        records: list[dict[str, Any]] = []
        for annotator_id in selected_annotators:
            boxes: list[dict[str, Any]] = []
            for truth_box_index, truth_box in enumerate(truth_boxes):
                omission_key = (photo_id, annotator_id, truth_box["truth_box_id"])
                omit = False
                if photo_id in missing_photo_ids and annotator_id == "vol_gamma":
                    omit = truth_box_index == 0
                if omit:
                    omitted_detections.append(
                        {
                            "photo_id": photo_id,
                            "annotator_id": annotator_id,
                            "truth_box_id": truth_box["truth_box_id"],
                        }
                    )
                    continue
                key = (photo_id, annotator_id)
                box_counters[key] = box_counters.get(key, 0) + 1
                box_id = f"B-{photo_id}-{annotator_id}-{box_counters[key]:02d}"
                x1, y1, x2, y2 = _jitter(
                    truth_box, image_width, image_height, rng
                )
                label = truth_box["label"]
                injected_kind = "normal"
                if photo_id in systematic_photo_ids and annotator_id == "vol_gamma" and truth_box_index == 0:
                    label = "Hemiptera"
                    injected_kind = "systematic_caliber"
                    x1, y1, x2, y2 = _clamp_box(
                        x1 + 0.008 * image_width,
                        y1 + 0.006 * image_height,
                        x2 + 0.008 * image_width,
                        y2 + 0.006 * image_height,
                        image_width,
                        image_height,
                    )
                boxes.append(
                    {
                        "box_id": box_id,
                        "x1": x1,
                        "y1": y1,
                        "x2": x2,
                        "y2": y2,
                        "label": label,
                    }
                )
                box_truth_refs[box_id] = {
                    "photo_id": photo_id,
                    "annotator_id": annotator_id,
                    "truth_box_id": truth_box["truth_box_id"],
                    "truth_label": truth_box["label"],
                    "label_correct": label == truth_box["label"],
                    "kind": injected_kind,
                }
            if photo_id in typo_photo_ids and annotator_id == "vol_gamma":
                key = (photo_id, annotator_id)
                box_counters[key] = box_counters.get(key, 0) + 1
                box_id = f"B-{photo_id}-{annotator_id}-{box_counters[key]:02d}"
                if typo_photo_ids.index(photo_id) % 2 == 0:
                    center_x, center_y = 0.065, 0.065
                else:
                    center_x, center_y = 0.935, 0.93
                typo_box = _make_truth_box(
                    photo_id,
                    90,
                    image_width,
                    image_height,
                    center_x,
                    center_y,
                    0.055,
                    0.065,
                    "Diptera" if photo_id in systematic_photo_ids else "Hymenoptera",
                )
                boxes.append(
                    {
                        "box_id": box_id,
                        "x1": typo_box["x1"],
                        "y1": typo_box["y1"],
                        "x2": typo_box["x2"],
                        "y2": typo_box["y2"],
                        "label": typo_box["label"],
                    }
                )
                box_truth_refs[box_id] = {
                    "photo_id": photo_id,
                    "annotator_id": annotator_id,
                    "truth_box_id": None,
                    "truth_label": None,
                    "label_correct": False,
                    "kind": "isolated_typo",
                }
                isolated_typos.append(
                    {
                        "photo_id": photo_id,
                        "annotator_id": annotator_id,
                        "box_id": box_id,
                    }
                )
            records.append(
                {
                    "record_id": f"R-{photo_id}-{annotator_id}",
                    "photo_id": photo_id,
                    "annotator_id": annotator_id,
                    "boxes": boxes,
                }
            )
        annotations_records.extend(records)
        truth_photos[photo_id] = {
            "true_boxes": truth_boxes,
            "annotators": selected_annotators,
            "single_annotator": len(selected_annotators) == 1,
            "systematic_disagreement": photo_id in systematic_photo_ids,
            "typo_photo": photo_id in typo_photo_ids,
            "missing_photo": photo_id in missing_photo_ids,
        }

    for cluster_index, photo_id in enumerate(systematic_photo_ids, start=1):
        wrong_box_ids = sorted(
            box_id
            for box_id, ref in box_truth_refs.items()
            if ref["photo_id"] == photo_id and ref["kind"] == "systematic_caliber"
        )
        systematic_truth.append(
            {
                "injection_id": f"SC{cluster_index:02d}",
                "photo_ids": [photo_id],
                "annotator_id": "vol_gamma",
                "true_label": "Coleoptera",
                "wrong_label": "Hemiptera",
                "wrong_box_ids": wrong_box_ids,
            }
        )

    expected_rejections: list[dict[str, Any]] = []
    if inject_invalid:
        first_valid_photo = photo_ids[0]
        invalid_record = {
            "record_id": "R-INVALID-01",
            "photo_id": first_valid_photo,
            "annotator_id": "vol_alpha",
            "boxes": [
                {
                    "box_id": "X-OUT-OF-BOUNDS",
                    "x1": 9000.0,
                    "y1": 10.0,
                    "x2": 9100.0,
                    "y2": 100.0,
                    "label": "Coleoptera",
                },
                {
                    "box_id": "X-UNKNOWN-LABEL",
                    "x1": 20.0,
                    "y1": 20.0,
                    "x2": 80.0,
                    "y2": 90.0,
                    "label": "Araneae",
                },
                {
                    "box_id": "X-REVERSED-COORD",
                    "x1": 100.0,
                    "y1": 100.0,
                    "x2": 40.0,
                    "y2": 40.0,
                    "label": "Diptera",
                },
            ],
        }
        annotations_records.append(invalid_record)
        expected_rejections.extend(
            [
                {"box_id": "X-OUT-OF-BOUNDS", "code": "E_BOX_OUT_OF_BOUNDS"},
                {"box_id": "X-UNKNOWN-LABEL", "code": "E_LABEL_UNKNOWN"},
                {"box_id": "X-REVERSED-COORD", "code": "E_BOX_AREA"},
            ]
        )
        annotations_records.append(
            {
                "record_id": "R-INVALID-02",
                "photo_id": "P-NOT-EXIST",
                "annotator_id": "vol_beta",
                "boxes": [
                    {
                        "box_id": "X-MISSING-PHOTO",
                        "x1": 1.0,
                        "y1": 1.0,
                        "x2": 20.0,
                        "y2": 20.0,
                        "label": "Diptera",
                    }
                ],
            }
        )
        expected_rejections.append(
            {"box_id": "X-MISSING-PHOTO", "code": "E_PHOTO_MISSING"}
        )
        annotations_records.append(
            {
                "record_id": "R-INVALID-03",
                "photo_id": photo_ids[1],
                "annotator_id": "vol_unknown",
                "boxes": [
                    {
                        "box_id": "X-UNKNOWN-ANNOTATOR",
                        "x1": 10.0,
                        "y1": 10.0,
                        "x2": 100.0,
                        "y2": 100.0,
                        "label": "Hemiptera",
                    }
                ],
            }
        )
        expected_rejections.append(
            {"box_id": "X-UNKNOWN-ANNOTATOR", "code": "E_ANNOTATOR_MISSING"}
        )

    class_catalog = {
        "batch_id": batch_id,
        "classes": [
            {"class_id": f"taxon-{index + 1:02d}", "name": label}
            for index, label in enumerate(DEFAULT_CLASSES)
        ],
    }
    photos_payload = {"batch_id": batch_id, "photos": photos}
    annotations_payload = {
        "batch_id": batch_id,
        "annotators": DEFAULT_ANNOTATORS,
        "records": annotations_records,
    }
    history_payload = {
        "batch_id": batch_id,
        "records": [
            {"annotator_id": annotator_id, **HISTORY_SEED[annotator_id]}
            for annotator_id in DEFAULT_ANNOTATORS
        ],
    }
    expected_expert_photo_ids = systematic_photo_ids
    expected_supplemental_photo_ids = sorted(
        set(typo_photo_ids) | set(missing_photo_ids) | {single_photo_id}
    )
    truth = {
        "batch_id": batch_id,
        "seed": seed,
        "classes": DEFAULT_CLASSES,
        "annotators": DEFAULT_ANNOTATORS,
        "photos": truth_photos,
        "truth_boxes_by_photo": truth_boxes_by_photo,
        "box_truth_refs": box_truth_refs,
        "injected": {
            "systematic_caliber_disagreements": systematic_truth,
            "isolated_typos": isolated_typos,
            "omitted_detections": omitted_detections,
            "single_annotator_photo_ids": [single_photo_id],
            "expected_rejections": expected_rejections,
        },
        "expected": {
            "expert_arbitration_photo_ids": expected_expert_photo_ids,
            "supplemental_labeling_photo_ids": expected_supplemental_photo_ids,
            "systematic_cluster_photo_count": len(systematic_photo_ids),
            "single_annotator_branch_photo_ids": [single_photo_id],
        },
    }
    _write_json(root / "class_catalog.json", class_catalog)
    _write_json(root / "photos.json", photos_payload)
    _write_json(root / "annotations.json", annotations_payload)
    _write_json(root / "history.json", history_payload)
    _write_json(root / "truth.json", truth)
    return truth
