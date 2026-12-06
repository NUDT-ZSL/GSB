from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Tuple

import cv2
import numpy as np

from .config import ProcessingConfig


@dataclass
class FeatureSet:
    keypoints: np.ndarray
    descriptors: np.ndarray
    octaves: np.ndarray
    responses: np.ndarray


@dataclass
class MatchSet:
    frame_indices: np.ndarray
    reference_indices: np.ndarray
    distances: np.ndarray
    frame_points: np.ndarray
    reference_points: np.ndarray

    def __len__(self) -> int:
        return int(self.frame_indices.size)

    def to_coordinate_lists(self, limit: int | None = None) -> List[Dict[str, object]]:
        count = len(self) if limit is None else min(limit, len(self))
        result: List[Dict[str, object]] = []
        for offset in range(count):
            result.append(
                {
                    "frame_index": int(self.frame_indices[offset]),
                    "reference_index": int(self.reference_indices[offset]),
                    "frame_point": [
                        round(float(self.frame_points[offset, 0]), 4),
                        round(float(self.frame_points[offset, 1]), 4),
                    ],
                    "reference_point": [
                        round(float(self.reference_points[offset, 0]), 4),
                        round(float(self.reference_points[offset, 1]), 4),
                    ],
                    "descriptor_distance": int(self.distances[offset]),
                }
            )
        return result


def detect_features(
    gray: np.ndarray,
    config: ProcessingConfig,
) -> FeatureSet:
    """Detect multi-scale corners with ORB's image pyramid and CLAHE preprocessing."""
    gray_u8 = np.clip(gray * 255.0, 0.0, 255.0).astype(np.uint8)
    clahe = cv2.createCLAHE(
        clipLimit=float(config.clahe_clip_limit),
        tileGridSize=(8, 8),
    )
    enhanced = clahe.apply(gray_u8)
    orb = cv2.ORB_create(
        nfeatures=int(config.feature_max),
        scaleFactor=float(config.orb_scale_factor),
        nlevels=int(config.orb_levels),
        edgeThreshold=int(config.orb_edge_threshold),
        patchSize=31,
        fastThreshold=int(config.orb_fast_threshold),
    )
    keypoints, descriptors = orb.detectAndCompute(enhanced, None)
    if descriptors is None or not keypoints:
        return FeatureSet(
            keypoints=np.empty((0, 2), dtype=np.float32),
            descriptors=np.empty((0, 32), dtype=np.uint8),
            octaves=np.empty((0,), dtype=np.int32),
            responses=np.empty((0,), dtype=np.float32),
        )
    points = np.asarray([kp.pt for kp in keypoints], dtype=np.float32)
    octaves = np.asarray([kp.octave for kp in keypoints], dtype=np.int32)
    responses = np.asarray([kp.response for kp in keypoints], dtype=np.float32)
    return FeatureSet(
        keypoints=points,
        descriptors=np.ascontiguousarray(descriptors),
        octaves=octaves,
        responses=responses,
    )


def _ratio_candidates(
    query_descriptors: np.ndarray,
    train_descriptors: np.ndarray,
    config: ProcessingConfig,
) -> Dict[int, Tuple[int, int]]:
    matcher = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=False)
    if len(train_descriptors) < 2 or len(query_descriptors) == 0:
        return {}
    raw = matcher.knnMatch(query_descriptors, train_descriptors, k=2)
    result: Dict[int, Tuple[int, int]] = {}
    for pair in raw:
        if len(pair) < 2:
            continue
        first, second = pair
        if first.distance <= config.match_ratio * second.distance:
            result[int(first.queryIdx)] = (int(first.trainIdx), int(first.distance))
    return result


def bidirectional_ratio_matches(
    frame_features: FeatureSet,
    reference_features: FeatureSet,
    config: ProcessingConfig,
) -> MatchSet:
    """Apply mutual nearest checks and Lowe's ratio test in both directions."""
    if (
        len(frame_features.descriptors) < 2
        or len(reference_features.descriptors) < 2
    ):
        return _empty_match_set()
    frame_to_ref = _ratio_candidates(
        frame_features.descriptors, reference_features.descriptors, config
    )
    ref_to_frame = _ratio_candidates(
        reference_features.descriptors, frame_features.descriptors, config
    )
    frame_indices: List[int] = []
    reference_indices: List[int] = []
    distances: List[int] = []
    for frame_index, (reference_index, distance) in sorted(frame_to_ref.items()):
        reverse = ref_to_frame.get(reference_index)
        if reverse is None or reverse[0] != frame_index:
            continue
        frame_indices.append(frame_index)
        reference_indices.append(reference_index)
        distances.append(min(distance, reverse[1]))
    if not frame_indices:
        return _empty_match_set()
    frame_array = np.asarray(frame_indices, dtype=np.int64)
    reference_array = np.asarray(reference_indices, dtype=np.int64)
    return MatchSet(
        frame_indices=frame_array,
        reference_indices=reference_array,
        distances=np.asarray(distances, dtype=np.int32),
        frame_points=frame_features.keypoints[frame_array].astype(np.float32),
        reference_points=reference_features.keypoints[reference_array].astype(np.float32),
    )


def _empty_match_set() -> MatchSet:
    return MatchSet(
        frame_indices=np.empty((0,), dtype=np.int64),
        reference_indices=np.empty((0,), dtype=np.int64),
        distances=np.empty((0,), dtype=np.int32),
        frame_points=np.empty((0, 2), dtype=np.float32),
        reference_points=np.empty((0, 2), dtype=np.float32),
    )


def feature_summary(feature_set: FeatureSet) -> Dict[str, object]:
    if len(feature_set.keypoints) == 0:
        return {"keypoints": 0, "octaves": {}, "response_p90": 0.0}
    octave_counts: Dict[str, int] = {}
    for octave in feature_set.octaves:
        key = str(int(octave))
        octave_counts[key] = octave_counts.get(key, 0) + 1
    return {
        "keypoints": int(len(feature_set.keypoints)),
        "octaves": octave_counts,
        "response_p90": round(float(np.percentile(feature_set.responses, 90)), 5),
    }
