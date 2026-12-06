"""流水线编排：加载样本 -> 条件构建 -> 补全 -> 评分 -> 构造判定 ->
替代条件建议 -> 拼接 -> 快照与编录条目导出。"""

from __future__ import annotations

import hashlib
import json
import os

import numpy as np
from PIL import Image

from . import CONDITION_TEXT_VERSION
from .alternatives import review_intervals, suggest_alternatives
from .conditions import (
    build_condition_latent,
    extract_dip,
    structural_condition,
    text_vector,
    to_gray,
)
from .continuity import score_interval
from .generator import load_sample
from .inpaint import (
    base_rgb_from_text,
    condition_angles,
    grain_px_from_text,
    inpaint_segment,
)
from .masks import mask_row_bands
from .record import save_entry
from .stitch import stitch_segments
from .structures import judge_interval

WINDOW = 16


def _write_json(obj, path):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)


def run_pipeline(sample_dir: str, run_dir: str, borehole_id: str = "BH-001") -> dict:
    sample = load_sample(sample_dir)
    seed = sample.seed
    os.makedirs(run_dir, exist_ok=True)
    comp_dir = os.path.join(run_dir, "completed")
    lat_dir = os.path.join(run_dir, "latents")
    os.makedirs(comp_dir, exist_ok=True)
    os.makedirs(lat_dir, exist_ok=True)

    conditions_out = []
    score_records = []
    structure_records = []
    alternatives_out = []
    completed_images = []
    masks = []
    intervals_out = []
    inconsistent_out = []

    for seg in sample.segments:
        i = seg.index
        gray = to_gray(seg.image)
        text = seg.meta["text"]
        text_vec = text_vector(text)
        bands = mask_row_bands(seg.mask)
        completed = seg.image.copy()
        seg_conditions = []
        for band_idx, (y0, y1) in enumerate(bands):
            above = gray[max(0, y0 - WINDOW): y0, :]
            below = gray[y1: min(gray.shape[0], y1 + WINDOW), :]
            struct = structural_condition(above, below)
            cond_latent, cond_record = build_condition_latent(
                struct["vector"], text_vec
            )
            angles = condition_angles(
                struct["dom_above"], struct["dom_below"], extract_dip(text)
            )
            grain_px = grain_px_from_text(text)
            base_rgb = base_rgb_from_text(text, (128, 128, 128))
            # 单条带补全：构造仅含该条带的掩码视图，保证逐带潜变量序列独立
            band_mask = np.zeros_like(seg.mask)
            band_mask[y0:y1, :] = seg.mask[y0:y1, :]
            completed, band_list = inpaint_segment(
                completed, band_mask, cond_latent, angles, grain_px, base_rgb,
                seed, i, 0,
            )
            for band in band_list:
                np.save(
                    os.path.join(lat_dir, f"seg{i}_band{band_idx}_traj.npy"),
                    band["trajectory"],
                )
            cond_record.update(
                {
                    "segment": i,
                    "band_index": band_idx,
                    "interval": [y0, y1],
                    "text": text,
                    "dom_above": round(struct["dom_above"], 4),
                    "dom_below": round(struct["dom_below"], 4),
                    "decode_angles": [round(angles[0], 4), round(angles[1], 4)],
                }
            )
            seg_conditions.append(cond_record)

            rec = score_interval(completed, seg.mask, y0, y1)
            rec.update({"segment": i, "y0": y0, "y1": y1,
                        "interval_id": f"seg{i}-band{band_idx}"})
            verdict = judge_interval(completed, y0, y1)
            rec["verdict"] = verdict["verdict"]
            score_records.append(rec)
            structure_records.append(
                dict(verdict, segment=i, interval=[y0, y1],
                     expected=seg.meta["expected_verdict"])
            )
            if rec["below_threshold"] or rec["verdict"] == "drift":
                for cand in suggest_alternatives(rec, text):
                    alternatives_out.append(
                        dict(cand, segment=i, interval=[y0, y1])
                    )
            intervals_out.append(
                {
                    "interval_id": f"seg{i}-band{band_idx}",
                    "segment": i,
                    "interval": [y0, y1],
                    "type": "generated",
                }
            )
            for region in rec["inconsistent_regions"]:
                inconsistent_out.append(
                    dict(region, segment=i, interval=[y0, y1])
                )
        conditions_out.extend(seg_conditions)
        completed_images.append(completed)
        masks.append(seg.mask)
        Image.fromarray(completed, "RGB").save(os.path.join(comp_dir, f"seg{i}.png"))

    profile, stitch_record = stitch_segments(completed_images, masks)
    Image.fromarray(profile, "RGB").save(os.path.join(run_dir, "profile.png"))

    reviews = review_intervals(score_records)
    snapshot = {
        "seed": seed,
        "condition_text_version": CONDITION_TEXT_VERSION,
        "mask_version": sample.meta["mask_version"],
        "mask_version_algo": sample.meta["mask_version_algo"],
        "config_hash": hashlib.sha1(
            json.dumps(
                {"window": WINDOW, "seed": seed,
                 "texts": [s.meta["text"] for s in sample.segments]},
                ensure_ascii=False, sort_keys=True,
            ).encode("utf-8")
        ).hexdigest(),
    }

    _write_json(conditions_out, os.path.join(run_dir, "conditions.json"))
    _write_json(score_records, os.path.join(run_dir, "scores.json"))
    _write_json(structure_records, os.path.join(run_dir, "structures.json"))
    _write_json(
        {"candidates": alternatives_out, "review_intervals": reviews},
        os.path.join(run_dir, "alternatives.json"),
    )
    _write_json(stitch_record, os.path.join(run_dir, "stitch_record.json"))
    _write_json(snapshot, os.path.join(run_dir, "snapshot.json"))

    segments_out = []
    for seg in sample.segments:
        has_mask = bool((seg.mask > 0).any())
        segments_out.append(
            {
                "index": seg.index,
                "type": "measured",
                "has_generated": has_mask,
                "image": f"completed/seg{seg.index}.png",
                "text": seg.meta["text"],
            }
        )
    entry = {
        "entry_id": f"{borehole_id}-seed{seed}",
        "borehole_id": borehole_id,
        "seed": seed,
        "segments": segments_out,
        "intervals": intervals_out,
        "scores": [
            {
                "interval_id": r["interval_id"],
                "score": r["score"],
                "deviation_deg": r["deviation_deg"],
                "verdict": r["verdict"],
            }
            for r in score_records
        ],
        "inconsistent_regions": inconsistent_out,
        "stitch_record": stitch_record,
        "snapshot": snapshot,
        "artifacts": {
            "profile": "profile.png",
            "conditions": "conditions.json",
            "scores": "scores.json",
            "structures": "structures.json",
            "alternatives": "alternatives.json",
        },
    }
    entry_path = os.path.join(run_dir, "catalog_entry.json")
    save_entry(entry, entry_path)
    return {
        "run_dir": run_dir,
        "entry": entry_path,
        "profile": os.path.join(run_dir, "profile.png"),
        "scores": score_records,
        "structures": structure_records,
        "reviews": reviews,
    }
