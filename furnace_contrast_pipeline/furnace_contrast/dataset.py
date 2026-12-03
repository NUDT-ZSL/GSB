from __future__ import annotations

from typing import Any

import numpy as np

from .config import Config
from .constants import NORMAL_CODE, TOTAL_RAW_CHANNELS


def segment_dataset(dataset: dict[str, Any], cfg: Config) -> dict[str, Any]:
    """Cut per-minute kiln series into fixed windows and normalize channels."""
    window = cfg.window_minutes
    stride = cfg.stride_minutes
    segments: list[dict[str, Any]] = []
    raw_windows: list[np.ndarray] = []
    valid_mask_rows: list[np.ndarray] = []
    tail_stats = {
        "tail_policy": cfg.tail_policy,
        "kilns_with_tail": 0,
        "tail_region_minutes": 0,
        "dropped_tail_fragments": 0,
        "padded_tail_fragments": 0,
        "dropped_tail_minutes": 0,
        "padded_tail_minutes": 0,
    }

    for kiln in dataset["kiln_series"]:
        kiln_index = int(kiln["kiln_index"])
        minutes = int(kiln["minutes"])
        temperature = kiln["temperature"]
        texture = kiln["texture"]
        pressure = kiln["pressure"]
        grid_starts = list(range(0, minutes - window + 1, stride))
        kiln_tail_minutes = max(0, minutes - (grid_starts[-1] + window))

        def add_window(start: int, window_index: int, padding_minutes: int) -> None:
            actual_minutes = window - padding_minutes
            end_actual = min(start + window, minutes)
            x = np.zeros((TOTAL_RAW_CHANNELS, window), dtype=float)
            x[0, :actual_minutes] = temperature[start:end_actual, 0]
            x[1:5, :actual_minutes] = texture[start:end_actual, : cfg.texture_dim].T
            x[5, :actual_minutes] = pressure[start:end_actual, 0]

            overlap_event = None
            overlap_minutes = 0
            for event in dataset["events"]:
                if int(event["kiln_index"]) != kiln_index:
                    continue
                overlap = max(
                    0,
                    min(end_actual, int(event["end_minute"]))
                    - max(start, int(event["start_minute"])),
                )
                if overlap > overlap_minutes:
                    overlap_minutes = overlap
                    overlap_event = event

            if overlap_event is not None and overlap_minutes >= cfg.event_min_overlap_minutes:
                category_code = overlap_event["defect_code"]
                defect_category = overlap_event["defect_category"]
                anomaly_type = overlap_event["anomaly_type"]
                event_id = overlap_event["event_id"]
                defect_record_id = overlap_event["defect_record_id"]
                batch_report_id = overlap_event["batch_report_id"]
                is_anomaly = True
            else:
                category_code = NORMAL_CODE
                defect_category = "正常"
                anomaly_type = "none"
                event_id = None
                defect_record_id = None
                batch_report_id = None
                is_anomaly = False

            segment_id = f"SEG-K{kiln_index + 1:02d}-W{window_index:03d}"
            segments.append(
                {
                    "segment_id": segment_id,
                    "kiln_id": kiln["kiln_id"],
                    "kiln_index": kiln_index,
                    "window_index": int(window_index),
                    "start_minute": int(start),
                    "nominal_end_minute": int(start + window),
                    "actual_end_minute": int(end_actual),
                    "window_minutes": window,
                    "valid_minutes": int(actual_minutes),
                    "padding_minutes": int(padding_minutes),
                    "overlap_event_minutes": int(overlap_minutes),
                    "is_anomaly": is_anomaly,
                    "anomaly_type": anomaly_type,
                    "category_code": category_code,
                    "defect_category": defect_category,
                    "event_id": event_id,
                    "defect_record_id": defect_record_id,
                    "batch_report_id": batch_report_id,
                    "split": "train",
                }
            )
            raw_windows.append(x)
            mask = np.ones(window, dtype=bool)
            if padding_minutes > 0:
                mask[actual_minutes:] = False
            valid_mask_rows.append(mask)

        for window_index, start in enumerate(grid_starts):
            add_window(start, window_index, 0)

        if kiln_tail_minutes > 0:
            tail_stats["kilns_with_tail"] += 1
            tail_stats["tail_region_minutes"] += int(kiln_tail_minutes)
            tail_candidate_start = grid_starts[-1] + stride
            if cfg.tail_policy == "drop":
                tail_stats["dropped_tail_fragments"] += 1
                tail_stats["dropped_tail_minutes"] += int(kiln_tail_minutes)
            else:
                actual_minutes = min(window, max(0, minutes - tail_candidate_start))
                padding_minutes = window - actual_minutes
                if actual_minutes > 0 and padding_minutes > 0:
                    add_window(tail_candidate_start, len(grid_starts), padding_minutes)
                    tail_stats["padded_tail_fragments"] += 1
                    tail_stats["padded_tail_minutes"] += int(padding_minutes)

    x_raw = np.stack(raw_windows, axis=0).astype(float)
    valid_mask = np.stack(valid_mask_rows, axis=0)

    # Fixed held-out validation: one maximum-overlap window per injected event.
    # Every event retains at least one other training window under the configured grid.
    for event in dataset["events"]:
        event_segments = [
            seg for seg in segments if seg["event_id"] == event["event_id"]
        ]
        if not event_segments:
            raise ValueError(f"事件 {event['event_id']} 未切出满足重叠阈值的片段")
        if cfg.validation_anomaly_per_event == 1:
            chosen = max(
                event_segments,
                key=lambda seg: (seg["overlap_event_minutes"], -seg["window_index"]),
            )
            chosen["split"] = "validation"

    train_indices = np.array(
        [i for i, seg in enumerate(segments) if seg["split"] == "train"], dtype=int
    )
    validation_indices = np.array(
        [i for i, seg in enumerate(segments) if seg["split"] == "validation"], dtype=int
    )

    channel_names = ["temperature"]
    channel_names.extend([f"texture_{name}" for name in dataset["texture_feature_names"]])
    channel_names.append("pressure")

    mean = np.zeros(TOTAL_RAW_CHANNELS, dtype=float)
    std = np.ones(TOTAL_RAW_CHANNELS, dtype=float)
    train_mask = np.zeros(len(segments), dtype=bool)
    train_mask[train_indices] = True
    for channel in range(TOTAL_RAW_CHANNELS):
        valid_values = x_raw[train_mask, channel, :][valid_mask[train_mask, :]]
        mean[channel] = float(valid_values.mean())
        std[channel] = float(valid_values.std())
        if std[channel] < 1e-6:
            std[channel] = 1.0

    x_normalized = (x_raw - mean[None, :, None]) / std[None, :, None]
    x_normalized *= valid_mask[:, None, :]

    return {
        "segments": segments,
        "x_raw": x_raw,
        "x": x_normalized.astype(float),
        "valid_mask": valid_mask,
        "train_indices": train_indices,
        "validation_indices": validation_indices,
        "normalization": {
            "policy": "train_split_valid_minute_channel_zscore",
            "channel_names": channel_names,
            "mean": [float(v) for v in mean],
            "std": [float(v) for v in std],
        },
        "tail_stats": tail_stats,
    }


def build_pairs(train_segments: list[dict[str, Any]], cfg: Config) -> dict[str, Any]:
    """Build temporal-adjacent positives and rule-defined negatives."""
    n = len(train_segments)
    kiln_index = np.array([seg["kiln_index"] for seg in train_segments], dtype=int)
    category_code = np.array([seg["category_code"] for seg in train_segments], dtype=str)
    segment_id = [seg["segment_id"] for seg in train_segments]

    positive_i: list[int] = []
    positive_j: list[int] = []
    positive_pairs: set[tuple[int, int]] = set()
    by_kiln: dict[int, dict[int, int]] = {}
    for row, seg in enumerate(train_segments):
        by_kiln.setdefault(int(seg["kiln_index"]), {})[int(seg["window_index"])] = row

    for kiln_id, window_map in by_kiln.items():
        ordered_windows = sorted(window_map)
        for left_window, right_window in zip(ordered_windows[:-1], ordered_windows[1:]):
            left_row = window_map[left_window]
            right_row = window_map[right_window]
            if category_code[left_row] != category_code[right_row]:
                continue
            pair = (min(left_row, right_row), max(left_row, right_row))
            if pair in positive_pairs:
                continue
            positive_pairs.add(pair)
            positive_i.append(pair[0])
            positive_j.append(pair[1])

    negative_i: list[int] = []
    negative_j: list[int] = []
    for i in range(n):
        for j in range(i + 1, n):
            if kiln_index[i] != kiln_index[j] or category_code[i] != category_code[j]:
                negative_i.append(i)
                negative_j.append(j)

    pos_i = np.asarray(positive_i, dtype=int)
    pos_j = np.asarray(positive_j, dtype=int)
    neg_i = np.asarray(negative_i, dtype=int)
    neg_j = np.asarray(negative_j, dtype=int)

    neg_cross_kiln = kiln_index[neg_i] != kiln_index[neg_j]
    neg_same_kiln = ~neg_cross_kiln
    neg_same_category = category_code[neg_i] == category_code[neg_j]
    neg_same_defect = neg_same_category & (category_code[neg_i] != NORMAL_CODE)

    pair_class = np.full(len(neg_i), "cross_kiln_diff_defect", dtype=object)
    pair_class[neg_same_kiln & ~neg_same_category] = "same_kiln_diff_defect"
    pair_class[neg_cross_kiln & neg_same_defect] = "cross_kiln_same_defect"
    pair_class[neg_cross_kiln & neg_same_category & ~neg_same_defect] = "cross_kiln_same_normal"

    positive_counts = np.zeros(n, dtype=int)
    negative_counts = np.zeros(n, dtype=int)
    for i, j in zip(pos_i, pos_j):
        positive_counts[i] += 1
        positive_counts[j] += 1
    for i, j in zip(neg_i, neg_j):
        negative_counts[i] += 1
        negative_counts[j] += 1

    fragment_pair_stats = []
    for row, seg in enumerate(train_segments):
        fragment_pair_stats.append(
            {
                "segment_id": segment_id[row],
                "kiln_id": seg["kiln_id"],
                "window_index": seg["window_index"],
                "category_code": seg["category_code"],
                "defect_category": seg["defect_category"],
                "anomaly_type": seg["anomaly_type"],
                "event_id": seg["event_id"],
                "positive_pair_count": int(positive_counts[row]),
                "negative_pair_count": int(negative_counts[row]),
            }
        )

    negative_count = len(neg_i)
    cross_count = int(neg_cross_kiln.sum())
    class_counts = {
        "same_kiln_diff_defect": int(
            np.sum(pair_class == "same_kiln_diff_defect")
        ),
        "cross_kiln_same_defect": int(
            np.sum(pair_class == "cross_kiln_same_defect")
        ),
        "cross_kiln_diff_defect": int(
            np.sum(pair_class == "cross_kiln_diff_defect")
        ),
        "cross_kiln_same_normal": int(
            np.sum(pair_class == "cross_kiln_same_normal")
        ),
    }

    return {
        "positive_i": pos_i,
        "positive_j": pos_j,
        "negative_i": neg_i,
        "negative_j": neg_j,
        "negative_cross_kiln": neg_cross_kiln,
        "negative_same_category": neg_same_category,
        "negative_same_defect": neg_same_defect,
        "pair_class": pair_class,
        "fragment_pair_stats": fragment_pair_stats,
        "counts": {
            "train_fragments": n,
            "positive_pairs": int(len(pos_i)),
            "negative_pairs": negative_count,
            "cross_kiln_negative_pairs": cross_count,
            "same_kiln_negative_pairs": int(neg_same_kiln.sum()),
            "cross_kiln_negative_ratio": float(cross_count / negative_count) if negative_count else 0.0,
            **class_counts,
        },
    }
