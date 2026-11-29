"""固定种子样本生成：多观测季原始记录与确定性检索请求。"""

import random
from datetime import timedelta

from . import config
from .io_utils import write_json
from .schemas import SCHEMA_FIELDS

COUNTS_BY_SEASON = [60, 70, 80, 90, 100, 110, 120, 130, 140, 110, 120, 130]


def _raw_payload(version, core, extra):
    inverse = {}
    for source_field, target_field, _note in SCHEMA_FIELDS[version]:
        if target_field is not None:
            inverse[target_field] = source_field
    payload = {}
    for target_field, source_field in inverse.items():
        payload[source_field] = core[target_field]
    for source_field, value in extra.items():
        payload[source_field] = value
    return payload


def _extra_fields(version, rng, record_index):
    if version == "v1":
        return {
            "weather_note": rng.choice(["clear", "thin cirrus", "humid", "windy"]),
            "seeing_note": rng.choice(["good", "fair", "poor"]),
        }
    if version == "v2":
        return {
            "seeing_arcsec": round(rng.uniform(0.6, 2.4), 2),
            "program_code": f"PG-{version.upper()}-{record_index % 7:02d}",
        }
    return {
        "airmass": round(rng.uniform(1.02, 1.95), 3),
        "cloud_cover": round(rng.uniform(0.0, 0.35), 3),
        "pi_name": rng.choice(["Wei Chen", "Yang Liu", "Min Zhao", "Jing Wu"]),
    }


def _snap_to_grid(value, rng, width):
    if rng.random() < 0.18:
        index = round(value / width)
        return round(index * width, 6)
    return value


def build_queries():
    return [
        {
            "query_id": "Q1",
            "description": "中部天区 g/r 滤光片中等曝光",
            "ra_min": 110.0,
            "ra_max": 205.0,
            "dec_min": -12.0,
            "dec_max": 38.0,
            "filters": ["g", "r"],
            "exposure_min": 120.0,
            "exposure_max": 360.0,
            "seasons": [],
        },
        {
            "query_id": "Q2",
            "description": "宽天区 r 滤光片长曝光，覆盖赤经0度接缝",
            "ra_min": 330.0,
            "ra_max": 40.0,
            "dec_min": -40.0,
            "dec_max": 40.0,
            "filters": ["r"],
            "exposure_min": 240.0,
            "exposure_max": 600.0,
            "seasons": [],
        },
        {
            "query_id": "Q3",
            "description": "早期冷季 i 滤光片短曝光",
            "ra_min": 20.0,
            "ra_max": 160.0,
            "dec_min": 0.0,
            "dec_max": 60.0,
            "filters": ["i"],
            "exposure_min": 60.0,
            "exposure_max": 220.0,
            "seasons": [1, 2, 3, 4, 5],
        },
        {
            "query_id": "Q4",
            "description": "窄天区 z 滤光片超长曝光，预期无命中以验证空结果裁剪说明",
            "ra_min": 205.0,
            "ra_max": 225.0,
            "dec_min": 42.0,
            "dec_max": 55.0,
            "filters": ["z"],
            "exposure_min": 700.0,
            "exposure_max": 900.0,
            "seasons": [],
        },
    ]


def generate_sample(out_dir):
    rng = random.Random(config.SEED)
    sample_root = f"{out_dir}/sample"
    generated = []
    dedup_ledger = {}

    for season in range(1, config.N_SEASONS + 1):
        version = config.season_schema_version(season)
        count = COUNTS_BY_SEASON[season - 1]
        window_start = config.season_window_start(season)
        records = []

        for index in range(count):
            record_id = f"S{season:02d}-R{index:04d}"
            ra = _snap_to_grid(round(rng.uniform(0.0, 360.0), 6), rng, config.RA_BIN_WIDTH)
            dec = _snap_to_grid(
                round(rng.uniform(-88.0, 88.0), 6), rng, config.DEC_BIN_WIDTH
            )
            core = {
                "ra": ra,
                "dec": dec,
                "filter": rng.choice(config.FILTERS),
                "exposure": round(rng.uniform(30.0, 600.0), 2),
                "detector_config": rng.choice(config.DETECTOR_CONFIGS),
                "obs_ts": (
                    window_start + timedelta(seconds=rng.randrange(0, config.SEASON_WINDOW_DAYS * 86400))
                ).isoformat(),
            }
            extra = _extra_fields(version, rng, index)
            payload = _raw_payload(version, core, extra)
            records.append(
                {
                    "record_id": record_id,
                    "season": season,
                    "schema_version": version,
                    "payload": payload,
                }
            )
            dedup_ledger[(core["ra"], core["dec"], core["filter"])] = (
                record_id,
                season,
                core["obs_ts"],
            )
            generated.append((record_id, season, dict(core)))

        # 固定比例的跨季重复：复制上一季天区/滤光片相同的观测，时间戳更新。
        if season > 1:
            prior = [
                item
                for item in generated
                if item[1] == season - 1 and item[2]["detector_config"] in config.DETECTOR_CONFIGS
            ]
            rng.shuffle(prior)
            duplicate_count = 6 if season <= 8 else 4
            for dup_index, (_prior_id, _prior_season, prior_core) in enumerate(prior[:duplicate_count]):
                record_id = f"S{season:02d}-D{dup_index:04d}"
                core = dict(prior_core)
                core["exposure"] = round(rng.uniform(60.0, 560.0), 2)
                core["detector_config"] = rng.choice(config.DETECTOR_CONFIGS)
                core["obs_ts"] = (
                    window_start + timedelta(seconds=rng.randrange(0, 12 * 3600))
                ).isoformat()
                extra = _extra_fields(version, rng, count + dup_index)
                payload = _raw_payload(version, core, extra)
                records.append(
                    {
                        "record_id": record_id,
                        "season": season,
                        "schema_version": version,
                        "payload": payload,
                        "duplicate_of": _prior_id,
                    }
                )

        season_path = f"{sample_root}/season_{season:02d}.json"
        write_json(
            season_path,
            {"season": season, "schema_version": version, "records": records},
        )

    write_json(f"{sample_root}/queries.json", {"queries": build_queries()})
    write_json(
        f"{sample_root}/sample_manifest.json",
        {
            "seed": config.SEED,
            "n_seasons": config.N_SEASONS,
            "counts_by_season": COUNTS_BY_SEASON,
            "schema_versions": {
                str(season): config.season_schema_version(season)
                for season in range(1, config.N_SEASONS + 1)
            },
        },
    )
    return sample_root

