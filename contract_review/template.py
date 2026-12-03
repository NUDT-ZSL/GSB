"""Compare selected candidates against the contract template layout."""

from __future__ import annotations

from typing import Any

import numpy as np

from .config import Box, Config
from .disambiguate import ArbitrationResult, Candidate


CODE_MISSING_SIGNATURE = "MISSING_SIGNATURE"
CODE_MISSING_SEAL = "MISSING_SEAL"
CODE_SEAL_OUT_OF_BOUNDS = "SEAL_OUT_OF_BOUNDS"
CODE_SEAL_POSITION_OFFSET = "SEAL_POSITION_OFFSET"
CODE_SIGNATURE_POSITION_OFFSET = "SIGNATURE_POSITION_OFFSET"
CODE_SEAL_OVER_TEXT = "SEAL_OVER_TEXT"
CODE_CLASS_CONFLICT = "CLASS_CONFLICT"

SEVERITY = {
    CODE_MISSING_SIGNATURE: "high",
    CODE_MISSING_SEAL: "high",
    CODE_SEAL_OUT_OF_BOUNDS: "high",
    CODE_SEAL_OVER_TEXT: "medium",
    CODE_SEAL_POSITION_OFFSET: "medium",
    CODE_SIGNATURE_POSITION_OFFSET: "low",
    CODE_CLASS_CONFLICT: "high",
}


def detect_body_text_band_mask(
    gray_u8: np.ndarray, config: Config
) -> tuple[np.ndarray, list[Box], dict[str, Any]]:
    """Build a horizontal text-band mask from full-width row projections.

    Only the body band (above the signature block) is considered, so the
    signature frame's long baseline cannot masquerade as body text.  The mask
    is used to detect seals stamped over body text (``压字``).
    """
    height, width = gray_u8.shape
    y_min, y_max = 180, min(height, 815)
    row_dark = (gray_u8 < config.text_dark_threshold).sum(axis=1)
    row_threshold = max(120, int(0.15 * width))
    strong_rows = np.where(row_dark >= row_threshold)[0]
    strong_rows = strong_rows[(strong_rows >= y_min) & (strong_rows <= y_max)]

    bands: list[Box] = []
    if strong_rows.size:
        clusters: list[list[int]] = [[int(strong_rows[0])]]
        for row in strong_rows[1:]:
            row_i = int(row)
            if row_i - clusters[-1][-1] <= 6:
                clusters[-1].append(row_i)
            else:
                clusters.append([row_i])
        for cluster in clusters:
            bands.append(
                Box(0, max(0, cluster[0] - 4), width, min(height, cluster[-1] + 5))
            )

    mask = np.zeros((height, width), dtype=bool)
    for band in bands:
        mask[band.y0:band.y1, band.x0:band.x1] = True
    info = {
        "row_dark_threshold": row_threshold,
        "band_count": len(bands),
        "bands": [band.as_list() for band in bands],
    }
    return mask, bands, info


def _anomaly(
    page_id: str,
    code: str,
    message: str,
    *,
    class_name: str | None = None,
    candidate_id: str | None = None,
    candidate_box: list[int] | None = None,
    reference_box: list[int] | None = None,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "anomaly_id": f"{page_id}-{code}",
        "code": code,
        "severity": SEVERITY[code],
        "page_id": page_id,
        "class_name": class_name,
        "candidate_id": candidate_id,
        "candidate_box": candidate_box,
        "reference_box": reference_box,
        "message": message,
        "details": details or {},
    }


def build_anomalies(
    page_id: str,
    meta: dict[str, Any],
    arbitration: ArbitrationResult,
    text_band_mask: np.ndarray | None,
    config: Config,
    *,
    selected: dict[str, Candidate | None] | None = None,
) -> list[dict[str, Any]]:
    """Produce the per-page anomaly checklist linked to candidates or refs."""
    template = config.template
    anomalies: list[dict[str, Any]] = []
    if selected is not None:
        sig_candidate = selected.get("signature")
        seal_candidate = selected.get("seal")
    else:
        sig_candidate = arbitration.representative("signature")
        seal_candidate = arbitration.representative("seal")

    # ------------------------------------------------------------- signature
    if sig_candidate is None:
        anomalies.append(
            _anomaly(
                page_id,
                CODE_MISSING_SIGNATURE,
                "模板要求签署栏，但未检测到签署栏候选框，判定缺失签署。",
                class_name="signature",
                reference_box=template.signature_reference.as_list(),
                details={"expected_center": list(template.signature_reference.center),
                         "scenario": meta.get("scenario")},
            )
        )
    else:
        ref_cx, ref_cy = template.signature_reference.center
        cand_cx, cand_cy = sig_candidate.box.center
        distance = float(np.hypot(cand_cx - ref_cx, cand_cy - ref_cy))
        if distance > template.position_tolerance_px:
            anomalies.append(
                _anomaly(
                    page_id,
                    CODE_SIGNATURE_POSITION_OFFSET,
                    f"签署栏中心偏离模板参考位 {distance:.1f}px，超过容差 "
                    f"{template.position_tolerance_px:.0f}px。",
                    class_name="signature",
                    candidate_id=sig_candidate.candidate_id,
                    candidate_box=sig_candidate.box.as_list(),
                    reference_box=template.signature_reference.as_list(),
                    details={"center_distance_px": round(distance, 2),
                             "tolerance_px": template.position_tolerance_px},
                )
            )

    # ----------------------------------------------------------------- seal
    if seal_candidate is None:
        anomalies.append(
            _anomaly(
                page_id,
                CODE_MISSING_SEAL,
                "模板要求印章位，但未检测到印章候选框，判定缺失印章。",
                class_name="seal",
                reference_box=template.seal_reference.as_list(),
                details={"expected_center": list(template.seal_reference.center),
                         "scenario": meta.get("scenario")},
            )
        )
    else:
        box = seal_candidate.box
        safe = template.safe_rect()
        penetrations = {
            "left": safe.x0 - box.x0,
            "top": safe.y0 - box.y0,
            "right": box.x1 - safe.x1,
            "bottom": box.y1 - safe.y1,
        }
        positive = {edge: max(0, value) for edge, value in penetrations.items()}
        worst_edge = max(positive, key=positive.get)
        worst_pen = positive[worst_edge]
        if worst_pen > 1:
            anomalies.append(
                _anomaly(
                    page_id,
                    CODE_SEAL_OUT_OF_BOUNDS,
                    f"印章候选框越过页面边距约束（{worst_edge} 侧侵入 "
                    f"{worst_pen:.0f}px），判定印章越界。",
                    class_name="seal",
                    candidate_id=seal_candidate.candidate_id,
                    candidate_box=box.as_list(),
                    reference_box=safe.as_list(),
                    details={
                        "edge": worst_edge,
                        "penetration_px": round(worst_pen, 2),
                        "margins": {"x": template.margin_x, "y": template.margin_y},
                        "penetrations_px": {k: round(v, 2) for k, v in positive.items()},
                    },
                )
            )

        ref_cx, ref_cy = template.seal_reference.center
        cand_cx, cand_cy = box.center
        dx, dy = cand_cx - ref_cx, cand_cy - ref_cy
        distance = float(np.hypot(dx, dy))
        if distance > template.position_tolerance_px:
            anomalies.append(
                _anomaly(
                    page_id,
                    CODE_SEAL_POSITION_OFFSET,
                    f"印章中心偏离模板印章位 {distance:.1f}px（dx={dx:.0f}, dy={dy:.0f}），"
                    f"超过容差 {template.position_tolerance_px:.0f}px，判定盖章位置错误。",
                    class_name="seal",
                    candidate_id=seal_candidate.candidate_id,
                    candidate_box=box.as_list(),
                    reference_box=template.seal_reference.as_list(),
                    details={
                        "center_distance_px": round(distance, 2),
                        "delta_px": [round(dx, 2), round(dy, 2)],
                        "tolerance_px": template.position_tolerance_px,
                    },
                )
            )

        if text_band_mask is not None:
            crop_mask = text_band_mask[box.y0:box.y1, box.x0:box.x1]
            overlap_ratio = float(crop_mask.mean()) if crop_mask.size else 0.0
            if overlap_ratio >= template.text_overlap_ratio_thresh:
                anomalies.append(
                    _anomaly(
                        page_id,
                        CODE_SEAL_OVER_TEXT,
                        f"印章候选区域与正文文字行带重叠比例 {overlap_ratio:.2f}，"
                        "判定印章压字。",
                        class_name="seal",
                        candidate_id=seal_candidate.candidate_id,
                        candidate_box=box.as_list(),
                        details={"text_band_overlap_ratio": round(overlap_ratio, 4),
                                 "threshold": template.text_overlap_ratio_thresh},
                    )
                )

    # ------------------------------------------------------------- conflicts
    selected_ids = {
        candidate.candidate_id
        for candidate in (sig_candidate, seal_candidate)
        if candidate is not None
    }
    for pair in arbitration.conflicts:
        if selected is not None and selected_ids and not (
            pair.seal_candidate_id in selected_ids
            or pair.signature_candidate_id in selected_ids
        ):
            continue
        anomalies.append(
            _anomaly(
                page_id,
                CODE_CLASS_CONFLICT,
                "印章与签署栏候选显著重叠，类别归属冲突，需人工确认。",
                details=pair.to_dict(),
                candidate_id=pair.seal_candidate_id,
            )
        )

    anomalies.sort(key=lambda item: (item["severity"] != "high", item["code"]))
    for index, anomaly in enumerate(anomalies, start=1):
        anomaly["anomaly_id"] = f"{page_id}-A{index:02d}"
    return anomalies
