"""Deterministic synthetic observations and volunteer annotation histories."""

from __future__ import annotations

import json
import math
import random
from collections import Counter
from pathlib import Path
from typing import Any

from .config import (
    APP_VERSION,
    CATEGORIES,
    CATEGORY_LABELS,
    CONFUSION_PAIRS,
    SITE_CODES,
    SITE_NAMES,
    canonical_json,
    dataset_manifest_path,
    dataset_path,
    sha256_json,
    write_json,
)

GENERATOR_VERSION = "1.0.0"
VOLUNTEERS_PER_PHOTO = 5

BASE_TEMPLATES = {
    "galaxy": (
        "盘面明显延展，旋臂呈蓝白色，尘埃带穿过明亮核球，外围光晕低表面亮度。",
        "倾斜盘状结构清晰，双臂缠绕中央核区，星云状尘埃与年轻恒星成片分布。",
        "椭圆外晕包围致密核心，长轴方向有微弱旋臂，颜色由蓝白逐渐转红。",
        "宽视场中可见延展薄盘，旋臂之间有暗尘带，中心核球略呈扁球状。",
    ),
    "globular_cluster": (
        "成员星高度密集，中央呈球状聚集，古老恒星均匀分布，边缘亮度逐渐减弱。",
        "圆形恒星系统中央高度集中，外围成员星稀疏，整体颜色偏红且金属丰度偏低。",
        "大量点状恒星紧密包围核心，径向密度快速下降，暗弱成员星形成圆形包络。",
        "球对称星团中成员星数量众多，核区几乎无法分辨单颗恒星，边缘轮廓圆整。",
    ),
    "planetary_nebula": (
        "电离壳层呈环状，中央可见单颗恒星，内外瓣结构对称，表面亮度较高。",
        "圆形气体壳层向外膨胀，中央星位于几何中心，边缘有明亮电离弧和暗弱外晕。",
        "双瓣状发射结构围绕中央白矮星，内环边界清晰，外层气体颜色由蓝转红。",
        "对称环面与弱外晕相连，中央星贡献高能电离，整体呈紧凑而明亮的壳层。",
    ),
}

PAIR_TEMPLATES = {
    "galaxy__globular_cluster": {
        "galaxy": (
            "延展光晕中可见旋臂与暗尘带，中央核区明亮，外围恒星呈点状密集分布。",
            "中央聚集区被宽盘包围，盘面有蓝白旋臂，边缘暗弱星点形成近似圆形的包络。",
            "明亮核心周围出现延展薄盘和尘埃纹理，远端结构近似球状且成员星密度较高。",
        ),
        "globular_cluster": (
            "圆形星团中央高度聚集，外晕略呈盘状延展，成员星偏红并带有微弱尘埃纹理。",
            "古老恒星形成密集球状核心，外围存在低表面亮度延展包络，缺少清晰旋臂。",
            "核心成员星几乎连成一片，边缘星点呈圆对称分布，局部可见暗弱条状纹理。",
        ),
    },
    "galaxy__planetary_nebula": {
        "galaxy": (
            "环状光晕包围延展盘面，内部有蓝白旋臂，中央核球与外围气体边界相互重叠。",
            "薄盘结构出现对称亮环，中央区域偏亮，旋臂之间的尘埃带与电离壳层难以区分。",
            "中央高亮核区外有环状弧线，外层盘面延展且含年轻恒星，边缘颜色偏蓝。",
        ),
        "planetary_nebula": (
            "电离环包裹中央亮星，外瓣略有盘状延展，蓝色壳层中夹有暗弱尘埃纹理。",
            "对称壳层中央存在单颗高亮星，外围发射弧近似旋臂，整体边界呈圆形。",
            "明亮环面外围出现延展气体晕，中央星清晰，内部缺少成片点状恒星。",
        ),
    },
    "globular_cluster__planetary_nebula": {
        "globular_cluster": (
            "圆形致密核心外围有环状包络，大量偏红成员星围绕中心，边缘近似电离弧。",
            "球状星团中央聚集明显，外围星点形成明亮环带，局部颜色呈现蓝红过渡。",
            "成员星密度由中心向外快速下降，外围星点构成对称环状轮廓，中央为多星聚集。",
        ),
        "planetary_nebula": (
            "环状电离气体中央有高亮星，外围分布少量点状成员，核区结构近似密集聚集。",
            "对称壳层中央星明亮，内环边界清晰，外层弱发射晕中夹有偏红点状源。",
            "圆形气体环围绕中央单星，外围出现类似球状分布的点源，整体偏蓝且紧凑。",
        ),
    },
}


def _pair_key(left: str, right: str) -> str:
    return f"{left}__{right}"


def _normalized_entropy(counts: dict[str, int], total: int) -> float:
    entropy = 0.0
    for count in counts.values():
        if count <= 0:
            continue
        probability = count / total
        entropy -= probability * math.log(probability)
    return entropy / math.log(len(CATEGORIES))


def _make_votes(
    rng: random.Random,
    hidden_class: str,
    pair: tuple[str, str] | None,
    disagreement: bool,
) -> tuple[list[str], dict[str, int], float, float]:
    if not disagreement:
        votes = [hidden_class] * VOLUNTEERS_PER_PHOTO
        counts = {category: 0 for category in CATEGORIES}
        counts[hidden_class] = VOLUNTEERS_PER_PHOTO
        return votes, counts, 0.0, 0.0

    if pair is None:
        competing = rng.choice([name for name in CATEGORIES if name != hidden_class])
    else:
        competing = pair[1] if hidden_class == pair[0] else pair[0]

    hidden_votes = rng.choice((2, 3))
    competing_votes = VOLUNTEERS_PER_PHOTO - hidden_votes
    if hidden_votes == 3 and rng.random() < 0.5:
        competing_votes = 1
        remaining = VOLUNTEERS_PER_PHOTO - hidden_votes - competing_votes
        third_class = rng.choice(
            [
                name
                for name in CATEGORIES
                if name not in (hidden_class, competing)
            ]
        )
        labels = [hidden_class] * hidden_votes + [competing] * competing_votes
        labels += [third_class] * remaining
    else:
        labels = [hidden_class] * hidden_votes + [competing] * competing_votes
    rng.shuffle(labels)
    counts = {category: labels.count(category) for category in CATEGORIES}
    max_share = max(counts.values()) / VOLUNTEERS_PER_PHOTO
    entropy = _normalized_entropy(counts, VOLUNTEERS_PER_PHOTO)
    degree = round(max(entropy, 1.0 - max_share), 6)
    return labels, counts, degree, round(entropy, 6)


def _coordinates(
    rng: random.Random,
    center_ra: float,
    center_dec: float,
    scale_deg: float,
) -> tuple[float, float]:
    ra = (center_ra + rng.uniform(-scale_deg, scale_deg)) % 360.0
    dec = max(-85.0, min(85.0, center_dec + rng.uniform(-scale_deg, scale_deg)))
    return round(ra, 6), round(dec, 6)


def _template(
    rng: random.Random,
    hidden_class: str,
    pair: tuple[str, str] | None,
) -> str:
    if pair is None:
        return rng.choice(BASE_TEMPLATES[hidden_class])
    return rng.choice(PAIR_TEMPLATES[_pair_key(*pair)][hidden_class])


def generate_records(
    seed: int,
    regions: int = 60,
    groups_per_region: int = 4,
    singles_per_region: int = 4,
) -> list[dict[str, Any]]:
    rng = random.Random(seed + 1009)
    records: list[dict[str, Any]] = []
    photo_number = 1

    for region_index in range(regions):
        center_ra = round(rng.uniform(0.0, 360.0), 6)
        center_dec = round(rng.uniform(-65.0, 65.0), 6)
        region_id = f"R{region_index + 1:03d}"

        for group_index in range(groups_per_region):
            pair = CONFUSION_PAIRS[(region_index + group_index) % len(CONFUSION_PAIRS)]
            first_class = pair[(region_index + group_index) % 2]
            second_class = pair[1] if first_class == pair[0] else pair[0]
            group_id = f"{region_id}-G{group_index + 1}"
            candidate = group_index == 0

            for member_index, hidden_class in enumerate((first_class, second_class)):
                disagreement = candidate or (
                    not candidate and (region_index + group_index + member_index) % 2 == 0
                )
                votes, counts, degree, entropy = _make_votes(
                    rng, hidden_class, pair, disagreement
                )
                ra, dec = _coordinates(rng, center_ra, center_dec, 0.18)
                photo_id = f"SKY-{photo_number:06d}"
                photo_number += 1
                records.append(
                    {
                        "photo_id": photo_id,
                        "site_code": rng.choice(SITE_CODES),
                        "site_name": "",
                        "sky_region": region_id,
                        "pair_group_id": group_id,
                        "validation_group_candidate": candidate,
                        "ra_deg": ra,
                        "dec_deg": dec,
                        "structure_text": _template(rng, hidden_class, pair),
                        "hidden_class": hidden_class,
                        "category_display": CATEGORY_LABELS[hidden_class],
                        "confusion_pair": _pair_key(*pair),
                        "volunteer_annotations": votes,
                        "volunteer_vote_counts": counts,
                        "disagreement_label": disagreement,
                        "disagreement_degree": degree,
                        "vote_entropy": entropy,
                        "generator_seed": seed,
                        "generator_version": GENERATOR_VERSION,
                    }
                )

        for single_index in range(singles_per_region):
            hidden_class = rng.choice(CATEGORIES)
            pair = None
            disagreement = rng.random() < 0.42
            votes, counts, degree, entropy = _make_votes(
                rng, hidden_class, pair, disagreement
            )
            ra, dec = _coordinates(rng, center_ra, center_dec, 0.7)
            photo_id = f"SKY-{photo_number:06d}"
            photo_number += 1
            records.append(
                {
                    "photo_id": photo_id,
                    "site_code": rng.choice(SITE_CODES),
                    "site_name": "",
                    "sky_region": region_id,
                    "pair_group_id": None,
                    "validation_group_candidate": False,
                    "ra_deg": ra,
                    "dec_deg": dec,
                    "structure_text": _template(rng, hidden_class, None),
                    "hidden_class": hidden_class,
                    "category_display": CATEGORY_LABELS[hidden_class],
                    "confusion_pair": None,
                    "volunteer_annotations": votes,
                    "volunteer_vote_counts": counts,
                    "disagreement_label": disagreement,
                    "disagreement_degree": degree,
                    "vote_entropy": entropy,
                    "generator_seed": seed,
                    "generator_version": GENERATOR_VERSION,
                }
            )

    for record in records:
        record["site_name"] = SITE_NAMES[record["site_code"]]
    return records


def dataset_hash(records: list[dict[str, Any]]) -> str:
    return sha256_json(records)


def summarize_records(records: list[dict[str, Any]]) -> dict[str, Any]:
    category_counts = Counter(record["hidden_class"] for record in records)
    disagreement_counts = Counter(
        "disagreement" if record["disagreement_label"] else "consistent"
        for record in records
    )
    pair_counts = Counter(
        record["confusion_pair"]
        for record in records
        if record["confusion_pair"] is not None
    )
    return {
        "record_count": len(records),
        "category_counts": dict(sorted(category_counts.items())),
        "pool_counts": dict(sorted(disagreement_counts.items())),
        "confusion_pair_counts": dict(sorted(pair_counts.items())),
    }


def generate_dataset(
    seed: int,
    workspace: Path | None = None,
    regions: int = 60,
    groups_per_region: int = 4,
    singles_per_region: int = 4,
) -> dict[str, Any]:
    records = generate_records(
        seed=seed,
        regions=regions,
        groups_per_region=groups_per_region,
        singles_per_region=singles_per_region,
    )
    path = dataset_path(seed, workspace)
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [canonical_json(record) for record in records]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    fingerprint = dataset_hash(records)
    manifest = {
        "generator_version": GENERATOR_VERSION,
        "app_version": APP_VERSION,
        "seed": seed,
        "generation_parameters": {
            "regions": regions,
            "groups_per_region": groups_per_region,
            "singles_per_region": singles_per_region,
            "volunteers_per_photo": VOLUNTEERS_PER_PHOTO,
            "confusion_pairs": [_pair_key(*pair) for pair in CONFUSION_PAIRS],
        },
        "dataset_sha256": fingerprint,
        "dataset_path": str(path.relative_to(path.parent.parent)),
        "record_count": len(records),
        "summary": summarize_records(records),
    }
    write_json(dataset_manifest_path(seed, workspace), manifest)
    return manifest


def load_records(seed: int, workspace: Path | None = None) -> list[dict[str, Any]]:
    path = dataset_path(seed, workspace)
    records: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                records.append(json.loads(line))
    return records

