"""多版本观测记录 schema 描述与统一归档字段映射。"""

from .config import TARGET_FIELDS

UNMAPPED_REASONS = {
    "weather_note": "自由文本天气备注，统一模型没有对应结构化字段，无法可靠自动落位",
    "seeing_note": "自由文本视宁度备注，统一模型没有对应质量维度字段，无法自动落位",
    "seeing_arcsec": "视宁度质量指标，统一目标字段仅含天区/滤光片/曝光/探测器/时间戳，无对应槽位",
    "program_code": "观测项目管理编号，不属于统一归档目标字段，无法自动落位",
    "airmass": "大气质量质量指标，统一模型无对应槽位，无法自动落位",
    "cloud_cover": "云量比例环境指标，统一模型无对应槽位，无法自动落位",
    "pi_name": "责任人人名字段，统一模型无对应槽位且涉及人名信息，不自动落位",
}

SCHEMA_FIELDS = {
    "v1": [
        ("ra_deg", "ra", "直接取值，单位度"),
        ("dec_deg", "dec", "直接取值，单位度"),
        ("mag_filter", "filter", "字段改名后直接取值"),
        ("exposure_sec", "exposure", "字段改名，秒单位透传"),
        ("instrument", "detector_config", "字段改名后直接取值"),
        ("obs_time", "obs_ts", "字段改名，ISO8601 时间戳透传"),
        ("weather_note", None, UNMAPPED_REASONS["weather_note"]),
        ("seeing_note", None, UNMAPPED_REASONS["seeing_note"]),
    ],
    "v2": [
        ("ra_deg", "ra", "直接取值，单位度"),
        ("dec_deg", "dec", "直接取值，单位度"),
        ("mag_filter", "filter", "字段改名后直接取值"),
        ("exposure_sec", "exposure", "字段改名，秒单位透传"),
        ("instrument", "detector_config", "字段改名后直接取值"),
        ("obs_time", "obs_ts", "字段改名，ISO8601 时间戳透传"),
        ("seeing_arcsec", None, UNMAPPED_REASONS["seeing_arcsec"]),
        ("program_code", None, UNMAPPED_REASONS["program_code"]),
    ],
    "v3": [
        ("target_ra", "ra", "字段改名，度单位透传"),
        ("target_dec", "dec", "字段改名，度单位透传"),
        ("band", "filter", "字段改名后直接取值"),
        ("exposure_time", "exposure", "字段改名，秒单位透传"),
        ("detector", "detector_config", "字段改名后直接取值"),
        ("timestamp_utc", "obs_ts", "字段改名，ISO8601 时间戳透传"),
        ("airmass", None, UNMAPPED_REASONS["airmass"]),
        ("cloud_cover", None, UNMAPPED_REASONS["cloud_cover"]),
        ("pi_name", None, UNMAPPED_REASONS["pi_name"]),
    ],
}


def build_field_mapping(version):
    """输出某个 schema 版本到统一目标字段的映射清单。"""
    entries = []
    for source_field, target_field, note in SCHEMA_FIELDS[version]:
        entries.append(
            {
                "schema_version": version,
                "source_field": source_field,
                "target_field": target_field or "",
                "status": "mapped" if target_field else "unmapped",
                "note": note,
            }
        )
    return entries


def all_field_mappings():
    rows = []
    for version in SCHEMA_FIELDS:
        rows.extend(build_field_mapping(version))
    return rows


def convert_record(raw, version):
    """把一条原始记录转换为统一核心字段，同时分离无法自动落位的字段。"""
    core = {}
    unmapped = {}
    for source_field, target_field, _note in SCHEMA_FIELDS[version]:
        if source_field not in raw:
            raise ValueError(f"{version} 记录缺少字段 {source_field}: {raw}")
        if target_field is None:
            unmapped[source_field] = raw[source_field]
        else:
            core[target_field] = raw[source_field]
    missing = [field for field in TARGET_FIELDS if field not in core]
    if missing:
        raise ValueError(f"{version} 记录转换后缺少统一字段 {missing}")
    return core, unmapped

