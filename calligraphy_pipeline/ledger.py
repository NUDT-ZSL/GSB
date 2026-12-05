from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .image_ops import dilate_mask, gaussian_smooth
from .io_utils import canonical_json_bytes, sha256_bytes


@dataclass
class LedgerMaps:
    attribution: np.ndarray
    membership: np.ndarray
    affected_mask: np.ndarray
    raw_ink_weight: np.ndarray


def build_attribution_maps(
    stroke_masks: np.ndarray,
    mix: np.ndarray,
    analysis: dict[str, Any],
) -> LedgerMaps:
    count = int(stroke_masks.shape[0])
    membership_sigma = float(analysis.get("membership_sigma_px", 3.0))
    influence_radius = int(analysis.get("ledger_influence_radius_px", 12))
    ink_floor = float(analysis.get("ledger_ink_floor", 0.05))

    membership = np.stack(
        [gaussian_smooth(stroke_masks[index].astype(np.float64), membership_sigma) for index in range(count)],
        axis=0,
    )
    ink_evidence = np.where(mix >= ink_floor, mix, 0.0)
    raw_ink_weight = membership * ink_evidence[None, :, :]
    denominator = raw_ink_weight.sum(axis=0)
    attribution = np.zeros_like(raw_ink_weight)
    active = denominator > 1e-12
    attribution[:, active] = raw_ink_weight[:, active] / denominator[active]
    affected_mask = np.stack(
        [dilate_mask(stroke_masks[index].astype(bool), influence_radius) for index in range(count)],
        axis=0,
    )
    return LedgerMaps(
        attribution=attribution,
        membership=membership,
        affected_mask=affected_mask,
        raw_ink_weight=raw_ink_weight,
    )


def build_ledger(
    sample_id: str,
    seed: int,
    stroke_masks: np.ndarray,
    mix: np.ndarray,
    notch: dict[str, Any],
    analysis: dict[str, Any],
    *,
    stroke_ids: list[int] | None = None,
) -> dict[str, Any]:
    maps = build_attribution_maps(stroke_masks, mix, analysis)
    count = int(stroke_masks.shape[0])
    if stroke_ids is None:
        stroke_ids = list(range(1, count + 1))
    suppression_magnitude = np.asarray(notch["suppression_magnitude"], dtype=np.float64)
    removed_response = np.asarray(notch["removed_response"], dtype=np.float64)
    total_attribution = float(maps.attribution.sum())

    rows: list[dict[str, Any]] = []
    average_shares: dict[str, float] = {}
    global_shares: dict[str, float] = {}
    for index, stroke_id in enumerate(stroke_ids):
        affected = maps.affected_mask[index]
        domain_count = int(affected.sum())
        ink_mass = float(maps.raw_ink_weight[index][affected].sum())
        suppression_amount = float((suppression_magnitude * maps.membership[index])[affected].sum())
        suppression_energy = float((removed_response * removed_response * maps.membership[index])[affected].sum())
        attribution_sum = float(maps.attribution[index].sum())
        mean_pixel_share = float(maps.attribution[index].mean())
        global_share = attribution_sum / total_attribution if total_attribution > 1e-12 else 0.0
        domain_mean_weight = float(maps.attribution[index][affected].mean()) if domain_count else 0.0
        average_shares[str(stroke_id)] = round(mean_pixel_share, 8)
        global_shares[str(stroke_id)] = round(global_share, 8)
        rows.append(
            {
                "stroke_id": int(stroke_id),
                "affected_pixel_count": domain_count,
                "mask_pixel_count": int(stroke_masks[index].sum()),
                "ink_contribution_mass": round(ink_mass, 6),
                "texture_suppression_amount_gray_levels": round(suppression_amount, 6),
                "texture_suppression_energy": round(suppression_energy, 6),
                "normalized_attribution_sum": round(attribution_sum, 6),
                "average_contribution_share_over_image": round(mean_pixel_share, 8),
                "global_contribution_share": round(global_share, 8),
                "mean_normalized_weight_in_influence_domain": round(domain_mean_weight, 8),
                "pixel_set_file": f"ledger/stroke_{int(stroke_id):02d}_affected_pixels.csv",
                "attribution_map_key": f"attribution[{index}]",
            }
        )

    ledger = {
        "sample_id": sample_id,
        "seed": int(seed),
        "formula": {
            "membership": "高斯软化逐笔画掩码，sigma=membership_sigma_px",
            "raw_ink_weight": "membership * max(mix, 0)（mix 低于 ledger_ink_floor 置零）",
            "normalized_weight": "raw_ink_weight_k / sum_j raw_ink_weight_j，逐像素归一化",
            "average_contribution_share_over_image": "mean_p attribution_k(p) over H*W",
            "global_contribution_share": "sum_p attribution_k(p) / sum_{j,p} attribution_j(p)",
            "texture_suppression_amount": "sum_p |scan-restored| * membership_k inside influence domain",
        },
        "analysis_parameters": {
            "membership_sigma_px": float(analysis.get("membership_sigma_px", 3.0)),
            "ledger_influence_radius_px": int(analysis.get("ledger_influence_radius_px", 12)),
            "ledger_ink_floor": float(analysis.get("ledger_ink_floor", 0.05)),
        },
        "stroke_count": count,
        "rows": rows,
        "average_contribution_share_by_stroke": average_shares,
        "global_contribution_share_by_stroke": global_shares,
        "totals": {
            "ink_contribution_mass": round(sum(row["ink_contribution_mass"] for row in rows), 6),
            "texture_suppression_amount_gray_levels": round(
                sum(row["texture_suppression_amount_gray_levels"] for row in rows), 6
            ),
            "texture_suppression_energy": round(sum(row["texture_suppression_energy"] for row in rows), 6),
            "normalized_attribution_total": round(total_attribution, 6),
            "sum_average_contribution_shares": round(sum(average_shares.values()), 8),
        },
        "canonical_sha256": None,
    }
    hash_payload = {key: value for key, value in ledger.items() if key != "canonical_sha256"}
    ledger["canonical_sha256"] = sha256_bytes(canonical_json_bytes(hash_payload))
    return ledger


def query_stroke_pixels(
    ledger_maps: LedgerMaps,
    stroke_index: int,
    *,
    include_all_affected: bool = True,
) -> list[dict[str, float | int]]:
    mask = ledger_maps.affected_mask[stroke_index] if include_all_affected else ledger_maps.membership[stroke_index] > 1e-6
    coordinates = np.argwhere(mask)
    rows: list[dict[str, float | int]] = []
    for row, col in coordinates:
        rows.append(
            {
                "row": int(row),
                "col": int(col),
                "x": int(col),
                "y": int(row),
                "membership": round(float(ledger_maps.membership[stroke_index, row, col]), 8),
                "attribution_share": round(float(ledger_maps.attribution[stroke_index, row, col]), 8),
                "raw_ink_weight": round(float(ledger_maps.raw_ink_weight[stroke_index, row, col]), 8),
            }
        )
    return rows
