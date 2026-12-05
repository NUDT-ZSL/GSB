"""Deterministic sample generator for dictionary/partition adjudication.

All generated logical times, identifiers and random cell counts are fixed by
``SEED``.  The generator only writes files under the requested storage root and
never accesses the network.
"""

from __future__ import annotations

import hashlib
import json
import random
from pathlib import Path
from typing import Any

from . import SEED


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _entry(code: str, canonical: str, label: str, aliases: list[str]) -> dict[str, Any]:
    return {
        "code": code,
        "canonical": canonical,
        "label": label,
        "aliases": aliases,
    }


def _column(name: str, data_type: str, description: str,
            code_domain: str | None = None, introduced_in: int = 1) -> dict[str, Any]:
    return {
        "name": name,
        "data_type": data_type,
        "description": description,
        "code_domain": code_domain,
        "introduced_in_version": introduced_in,
    }


def _build_versions() -> list[dict[str, Any]]:
    province_v1_entries = [
        _entry("110000", "PROV_BJ", "北京市", ["北京", "北京市", "京"]),
        _entry("120000", "PROV_TJ", "天津市", ["天津", "天津市", "津"]),
        _entry("130000", "PROV_HEB", "河北省", ["河北", "河北省", "冀"]),
        _entry("310000", "PROV_SH", "上海市", ["上海", "上海市", "沪"]),
        _entry("330000", "PROV_ZJ", "浙江省", ["浙江", "浙江省", "浙"]),
        _entry("440000", "PROV_GD", "广东省", ["广东", "广东省", "粤"]),
        _entry("JJJ", "REGION_JJJ", "京津冀统计大区（旧大区码）", ["京津冀", "京津翼", "JJJ大区"]),
    ]

    province_v2_entries = [
        _entry("110000", "PROV_BJ", "北京市", ["北京", "北京市", "京", "Beijing"]),
        _entry("120000", "PROV_TJ", "天津市", ["天津", "天津市", "津", "Tianjin"]),
        _entry("130000", "PROV_HEB", "河北省", ["河北", "河北省", "冀", "Hebei"]),
        _entry("310000", "PROV_SH", "上海市", ["上海", "上海市", "沪", "Shanghai"]),
        _entry("330000", "PROV_ZJ", "浙江省", ["浙江", "浙江省", "浙", "Zhejiang"]),
        _entry("440000", "PROV_GD", "广东省", ["广东", "广东省", "粤", "Guangdong"]),
    ]

    month_v1_entries = []
    month_v2_entries = []
    for month in range(1, 8):
        compact = f"2026{month:02d}"
        iso = f"2026-{month:02d}"
        canonical = f"M2026{month:02d}"
        label = f"2026年{month}月"
        month_v1_entries.append(
            _entry(
                iso,
                canonical,
                label,
                [f"2026-{month}", f"2026年{month}月", compact],
            )
        )
        month_v2_entries.append(
            _entry(
                compact,
                canonical,
                label,
                [iso, f"2026-{month}", f"2026年{month}月"],
            )
        )

    age_entries = [
        _entry("AGE_0_17", "AGE_BAND_0_17", "0-17岁", ["0-17", "0~17", "0至17", "未成年人"]),
        _entry("AGE_18_34", "AGE_BAND_18_34", "18-34岁", ["18-34", "18~34", "18至34", "青年"]),
        _entry("AGE_35_59", "AGE_BAND_35_59", "35-59岁", ["35-59", "35~59", "中年"]),
        _entry("AGE_60_PLUS", "AGE_BAND_60_PLUS", "60岁及以上", ["60+", "60岁以上", "60及以上", "老年"]),
    ]

    reason_v1_entries = [
        _entry("JOB", "REASON_JOB", "就业", ["就业", "工作", "job", "JOB"]),
        _entry("STUDY", "REASON_STUDY", "求学", ["求学", "上学", "study", "STUDY"]),
        _entry("FAMILY", "REASON_FAMILY", "随迁家属", ["随迁", "家属", "family", "FAMILY"]),
        _entry("OTHER", "REASON_OTHER", "其他", ["其它", "其他", "other", "OTHER"]),
    ]
    reason_v2_entries = reason_v1_entries + [
        _entry("RETURN", "REASON_RETURN", "回流返乡", ["回流", "返乡", "回流返乡", "return", "RETURN"]),
    ]

    reason_code_v2_entries = [
        _entry("RR_JOB", "REASON_JOB", "就业（标准原因码）", ["R_JOB", "就业标准码"]),
        _entry("RR_STUDY", "REASON_STUDY", "求学（标准原因码）", ["R_STUDY", "求学标准码"]),
        _entry("RR_FAMILY", "REASON_FAMILY", "随迁家属（标准原因码）", ["R_FAMILY", "家属标准码"]),
        _entry("RR_OTHER", "REASON_OTHER", "其他（标准原因码）", ["R_OTHER", "其他标准码"]),
        _entry("RR_RETURN", "REASON_RETURN", "回流返乡（新增标准原因码）", ["R_RETURN", "回流标准码"]),
    ]

    age_band_v3_entries = [
        _entry("AB_0_17", "AGE_BAND_0_17", "0-17岁", ["AB0", "0-17"]),
        _entry("AB_18_24", "AGE_BAND_18_24", "18-24岁", ["18-24", "AB1824"]),
        _entry("AB_25_34", "AGE_BAND_25_34", "25-34岁", ["25-34", "AB2534"]),
        _entry("AB_35_59", "AGE_BAND_35_59", "35-59岁", ["35-59", "AB3559"]),
        _entry("AB_60_PLUS", "AGE_BAND_60_PLUS", "60岁及以上", ["60+", "AB60"]),
    ]

    common_columns_v1 = [
        _column("row_id", "TEXT", "样本行唯一标识"),
        _column("partition_id", "TEXT", "物理分区标识"),
        _column("source_partition_id", "TEXT", "合并/归一化前行分区标识"),
        _column("lineage_id", "TEXT", "行迁移血缘标识"),
        _column("inflow_province_code", "TEXT", "流入省份编码", "PROVINCE_V1"),
        _column("stat_month", "TEXT", "统计月份编码", "MONTH_V1"),
        _column("age_group_code", "TEXT", "年龄段编码", "AGE_V1"),
        _column("flow_reason", "TEXT", "流动原因旧编码", "REASON_V1"),
        _column("person_count", "INTEGER", "人口数量"),
        _column("source_person_count", "INTEGER", "拆分前源单元格人口数量"),
        _column("provenance_tag", "TEXT", "样本生成来源标记"),
        _column("event_cohort", "TEXT", "事件队列标记"),
    ]

    columns_v2 = [dict(column) for column in common_columns_v1]
    for column in columns_v2:
        if column["name"] == "inflow_province_code":
            column["code_domain"] = "PROVINCE_V2"
        elif column["name"] == "stat_month":
            column["code_domain"] = "MONTH_V2"
        elif column["name"] == "age_group_code":
            column["code_domain"] = "AGE_V2"
        elif column["name"] == "flow_reason":
            column["code_domain"] = "REASON_V2"
    columns_v2.append(
        _column("flow_reason_code", "TEXT", "V2新增标准化流动原因编码列", "REASON_CODE_V2", 2)
    )

    columns_v3 = [dict(column) for column in columns_v2]
    for column in columns_v3:
        if column["name"] == "inflow_province_code":
            column["code_domain"] = "PROVINCE_V3"
        if column["name"] == "stat_month":
            column["code_domain"] = "MONTH_V3"
        elif column["name"] == "age_group_code":
            column["code_domain"] = "AGE_V3"
        elif column["name"] == "flow_reason":
            column["code_domain"] = "REASON_V3"
        elif column["name"] == "flow_reason_code":
            column["code_domain"] = "REASON_CODE_V3"
    columns_v3.append(
        _column("age_band_code", "TEXT", "V3新增精细年龄段编码列（回退后不可用）", "AGE_BAND_V3", 3)
    )

    return [
        {
            "version": 1,
            "version_code": "DICT-V1-2026Q1",
            "effective_at": "2026-01-01T00:00:00+08:00",
            "status": "SUPERSEDED",
            "description": "季度基线字典：ISO月份、省级码、基础年龄段与四类流动原因。",
            "columns": common_columns_v1,
            "code_domains": {
                "PROVINCE_V1": {
                    "field": "inflow_province_code",
                    "canonical_semantic": True,
                    "entries": province_v1_entries,
                },
                "MONTH_V1": {"field": "stat_month", "entries": month_v1_entries},
                "AGE_V1": {"field": "age_group_code", "entries": age_entries},
                "REASON_V1": {"field": "flow_reason", "entries": reason_v1_entries},
            },
        },
        {
            "version": 2,
            "version_code": "DICT-V2-2026Q2",
            "effective_at": "2026-04-01T00:00:00+08:00",
            "status": "RESTORED_ACTIVE_AFTER_ROLLBACK",
            "description": "Q2口径：月份改为YYYYMM，新增标准原因列与回流原因码，京津冀别名展开为三省编码。",
            "columns": columns_v2,
            "code_domains": {
                "PROVINCE_V2": {
                    "field": "inflow_province_code",
                    "entries": province_v2_entries,
                    "alias_expansions": {"京津冀": ["110000", "120000", "130000"]},
                },
                "MONTH_V2": {"field": "stat_month", "entries": month_v2_entries},
                "AGE_V2": {"field": "age_group_code", "entries": age_entries},
                "REASON_V2": {"field": "flow_reason", "entries": reason_v2_entries},
                "REASON_CODE_V2": {
                    "field": "flow_reason_code",
                    "entries": reason_code_v2_entries,
                },
            },
        },
        {
            "version": 3,
            "version_code": "DICT-V3-2026Q3",
            "effective_at": "2026-07-01T00:00:00+08:00",
            "status": "ROLLED_BACK",
            "description": "Q3精细年龄段字典；2026-07-15回退至V2，V3仅保留历史轨迹。",
            "columns": columns_v3,
            "code_domains": {
                "PROVINCE_V3": {"field": "inflow_province_code", "entries": province_v2_entries},
                "MONTH_V3": {"field": "stat_month", "entries": month_v2_entries},
                "AGE_V3": {"field": "age_group_code", "entries": age_entries},
                "REASON_V3": {"field": "flow_reason", "entries": reason_v2_entries},
                "REASON_CODE_V3": {"field": "flow_reason_code", "entries": reason_code_v2_entries},
                "AGE_BAND_V3": {"field": "age_band_code", "entries": age_band_v3_entries},
            },
        },
    ]


def _build_partitions() -> list[dict[str, Any]]:
    return [
        {
            "partition_id": "P_GZ_V1",
            "partition_name": "广州旧区划季度分区",
            "table_name": "partition_facts",
            "coverage": {
                "province_codes": ["440000"],
                "province_names": ["广东省"],
                "city_codes": ["440100"],
                "area_names": ["广州市"],
            },
            "effective_at": "2026-01-01T00:00:00+08:00",
            "retired_at": "2026-04-02T00:00:00+08:00",
            "dictionary_version": 1,
            "status": "MERGED_SOURCE",
            "reorganization": {
                "event_id": "EVT_MERGE_GZFS",
                "action": "MERGE",
                "role": "SOURCE",
                "lineage_id": "L-MERGE-GZFS-01",
                "target_partition_id": "P_GZFS_V2",
            },
        },
        {
            "partition_id": "P_FS_V1",
            "partition_name": "佛山旧区划季度分区",
            "table_name": "partition_facts",
            "coverage": {
                "province_codes": ["440000"],
                "province_names": ["广东省"],
                "city_codes": ["440600"],
                "area_names": ["佛山市"],
            },
            "effective_at": "2026-01-01T00:00:00+08:00",
            "retired_at": "2026-04-02T00:00:00+08:00",
            "dictionary_version": 1,
            "status": "MERGED_SOURCE",
            "reorganization": {
                "event_id": "EVT_MERGE_GZFS",
                "action": "MERGE",
                "role": "SOURCE",
                "lineage_id": "L-MERGE-GZFS-01",
                "target_partition_id": "P_GZFS_V2",
            },
        },
        {
            "partition_id": "P_BJ_V1",
            "partition_name": "北京V1季度分区",
            "table_name": "partition_facts",
            "coverage": {
                "province_codes": ["110000"],
                "province_names": ["北京市"],
                "city_codes": ["110100"],
                "area_names": ["北京市"],
            },
            "effective_at": "2026-01-01T00:00:00+08:00",
            "retired_at": "2026-04-01T00:00:00+08:00",
            "dictionary_version": 1,
            "status": "SUPERSEDED",
            "reorganization": None,
        },
        {
            "partition_id": "P_SH_V1",
            "partition_name": "上海V1季度分区",
            "table_name": "partition_facts",
            "coverage": {
                "province_codes": ["310000"],
                "province_names": ["上海市"],
                "city_codes": ["310100"],
                "area_names": ["上海市"],
            },
            "effective_at": "2026-01-01T00:00:00+08:00",
            "retired_at": "2026-04-01T00:00:00+08:00",
            "dictionary_version": 1,
            "status": "SUPERSEDED",
            "reorganization": None,
        },
        {
            "partition_id": "P_JJJ_REGION_V1",
            "partition_name": "京津冀旧大区编码分区",
            "table_name": "partition_facts",
            "coverage": {
                "province_codes": ["JJJ"],
                "province_names": ["京津冀统计大区"],
                "region_code": "JJJ",
                "member_province_codes": ["110000", "120000", "130000"],
                "area_names": ["北京市", "天津市", "河北省"],
            },
            "effective_at": "2026-01-01T00:00:00+08:00",
            "retired_at": "2026-04-01T00:00:00+08:00",
            "dictionary_version": 1,
            "status": "CODE_CALIBER_REPLACED",
            "reorganization": None,
        },
        {
            "partition_id": "P_GZFS_V2",
            "partition_name": "广佛合并V2分区",
            "table_name": "partition_facts",
            "coverage": {
                "province_codes": ["440000"],
                "province_names": ["广东省"],
                "city_codes": ["440100", "440600"],
                "area_names": ["广州市", "佛山市"],
            },
            "effective_at": "2026-04-02T00:00:00+08:00",
            "retired_at": None,
            "dictionary_version": 2,
            "status": "MERGED_TARGET",
            "reorganization": {
                "event_id": "EVT_MERGE_GZFS",
                "action": "MERGE",
                "role": "TARGET",
                "lineage_id": "L-MERGE-GZFS-01",
                "source_partition_ids": ["P_GZ_V1", "P_FS_V1"],
            },
        },
        {
            "partition_id": "P_BJ_V2",
            "partition_name": "北京V2标准省码分区",
            "table_name": "partition_facts",
            "coverage": {
                "province_codes": ["110000"],
                "province_names": ["北京市"],
                "city_codes": ["110100"],
                "area_names": ["北京市"],
            },
            "effective_at": "2026-04-01T00:00:00+08:00",
            "retired_at": None,
            "dictionary_version": 2,
            "status": "ACTIVE",
            "reorganization": None,
        },
        {
            "partition_id": "P_TJ_V2",
            "partition_name": "天津V2标准省码分区",
            "table_name": "partition_facts",
            "coverage": {
                "province_codes": ["120000"],
                "province_names": ["天津市"],
                "city_codes": ["120100"],
                "area_names": ["天津市"],
            },
            "effective_at": "2026-04-01T00:00:00+08:00",
            "retired_at": None,
            "dictionary_version": 2,
            "status": "ACTIVE",
            "reorganization": None,
        },
        {
            "partition_id": "P_HEB_V2",
            "partition_name": "河北V2标准省码分区",
            "table_name": "partition_facts",
            "coverage": {
                "province_codes": ["130000"],
                "province_names": ["河北省"],
                "city_codes": ["130100"],
                "area_names": ["石家庄市"],
            },
            "effective_at": "2026-04-01T00:00:00+08:00",
            "retired_at": None,
            "dictionary_version": 2,
            "status": "ACTIVE",
            "reorganization": None,
        },
        {
            "partition_id": "P_SH_V2",
            "partition_name": "上海V2标准省码分区",
            "table_name": "partition_facts",
            "coverage": {
                "province_codes": ["310000"],
                "province_names": ["上海市"],
                "city_codes": ["310100"],
                "area_names": ["上海市"],
            },
            "effective_at": "2026-04-01T00:00:00+08:00",
            "retired_at": None,
            "dictionary_version": 2,
            "status": "ACTIVE",
            "reorganization": None,
        },
        {
            "partition_id": "P_HZ_V2",
            "partition_name": "杭州V2回退后有效分区",
            "table_name": "partition_facts",
            "coverage": {
                "province_codes": ["330000"],
                "province_names": ["浙江省"],
                "city_codes": ["330100"],
                "area_names": ["杭州市"],
            },
            "effective_at": "2026-04-01T00:00:00+08:00",
            "retired_at": None,
            "dictionary_version": 2,
            "status": "ACTIVE_AFTER_ROLLBACK",
            "reorganization": {
                "event_id": "EVT_HZ_V3_REORG",
                "action": "SPLIT_SOURCE",
                "role": "SOURCE_AFTER_ROLLBACK",
                "lineage_id": "L-HZ-V3-SPLIT-01",
                "target_partition_ids": ["P_HZ_V3_WEST", "P_HZ_V3_EAST"],
            },
        },
        {
            "partition_id": "P_HZ_V3_WEST",
            "partition_name": "杭州西部V3重组分区",
            "table_name": "partition_facts",
            "coverage": {
                "province_codes": ["330000"],
                "province_names": ["浙江省"],
                "city_codes": ["330100"],
                "area_names": ["西湖区", "余杭区"],
            },
            "effective_at": "2026-07-01T00:00:00+08:00",
            "retired_at": "2026-07-15T00:00:00+08:00",
            "dictionary_version": 3,
            "status": "ROLLED_BACK_PARTITION",
            "reorganization": {
                "event_id": "EVT_HZ_V3_REORG",
                "action": "SPLIT",
                "role": "TARGET",
                "lineage_id": "L-HZ-V3-SPLIT-01",
                "source_partition_id": "P_HZ_V2",
            },
        },
        {
            "partition_id": "P_HZ_V3_EAST",
            "partition_name": "杭州东部V3重组分区",
            "table_name": "partition_facts",
            "coverage": {
                "province_codes": ["330000"],
                "province_names": ["浙江省"],
                "city_codes": ["330100"],
                "area_names": ["拱墅区", "钱塘区"],
            },
            "effective_at": "2026-07-01T00:00:00+08:00",
            "retired_at": "2026-07-15T00:00:00+08:00",
            "dictionary_version": 3,
            "status": "ROLLED_BACK_PARTITION",
            "reorganization": {
                "event_id": "EVT_HZ_V3_REORG",
                "action": "SPLIT",
                "role": "TARGET",
                "lineage_id": "L-HZ-V3-SPLIT-01",
                "source_partition_id": "P_HZ_V2",
            },
        },
        {
            "partition_id": "P_PLANNED_V3_FUTURE",
            "partition_name": "未来规划V3分区",
            "table_name": "partition_facts",
            "coverage": {
                "province_codes": ["330000"],
                "province_names": ["浙江省"],
                "city_codes": ["330100"],
                "area_names": ["未来科技城"],
            },
            "effective_at": "2026-08-01T00:00:00+08:00",
            "retired_at": None,
            "dictionary_version": 3,
            "status": "PLANNED",
            "reorganization": None,
        },
    ]


def _build_events() -> list[dict[str, Any]]:
    return [
        {
            "event_id": "EVT_DICT_V1_INIT",
            "event_type": "DICTIONARY_VERSION_PUBLISHED",
            "occurred_at": "2026-01-01T00:00:00+08:00",
            "before_version": None,
            "after_version": 1,
            "summary": "发布会话基线字典V1。",
            "changes": {"added_columns": ["row_id", "partition_id", "inflow_province_code", "stat_month", "age_group_code", "flow_reason", "person_count"]},
        },
        {
            "event_id": "EVT_DICT_V2_PUBLISHED",
            "event_type": "DICTIONARY_VERSION_PUBLISHED",
            "occurred_at": "2026-04-01T00:00:00+08:00",
            "before_version": 1,
            "after_version": 2,
            "summary": "发布Q2字典：新增标准化流动原因列与回流原因码，更新月份和省份编码口径。",
            "changes": {
                "added_columns": ["flow_reason_code"],
                "added_code_values": [
                    {"domain": "REASON_V2", "field": "flow_reason", "code": "RETURN", "label": "回流返乡"}
                ],
                "code_format_changes": [
                    {"field": "stat_month", "domain_before": "MONTH_V1", "domain_after": "MONTH_V2", "format_before": "YYYY-MM", "format_after": "YYYYMM", "canonical_aligned": True}
                ],
                "alias_expansions_added": [
                    {"domain": "PROVINCE_V2", "alias": "京津冀", "codes": ["110000", "120000", "130000"]}
                ],
            },
        },
        {
            "event_id": "EVT_MERGE_GZFS",
            "event_type": "PARTITION_MERGE",
            "occurred_at": "2026-04-02T00:00:00+08:00",
            "before_version": 1,
            "after_version": 2,
            "summary": "广州P_GZ_V1与佛山P_FS_V1合并为广佛P_GZFS_V2，行按血缘迁移。",
            "lineage": [
                {"lineage_id": "L-MERGE-GZFS-01", "from_partition_id": "P_GZ_V1", "to_partition_id": "P_GZFS_V2", "strategy": "MIGRATE_CELLS"},
                {"lineage_id": "L-MERGE-GZFS-01", "from_partition_id": "P_FS_V1", "to_partition_id": "P_GZFS_V2", "strategy": "MIGRATE_CELLS"},
            ],
            "affected_partition_ids": ["P_GZ_V1", "P_FS_V1", "P_GZFS_V2"],
        },
        {
            "event_id": "EVT_DICT_V3_PUBLISHED",
            "event_type": "DICTIONARY_VERSION_PUBLISHED",
            "occurred_at": "2026-07-01T00:00:00+08:00",
            "before_version": 2,
            "after_version": 3,
            "summary": "发布Q3精细年龄段字典V3，新增age_band_code列。",
            "changes": {"added_columns": ["age_band_code"], "added_domains": ["AGE_BAND_V3"]},
        },
        {
            "event_id": "EVT_HZ_V3_REORG",
            "event_type": "PARTITION_REORGANIZATION",
            "occurred_at": "2026-07-01T00:00:00+08:00",
            "before_version": 2,
            "after_version": 3,
            "summary": "杭州分区按新区划拆分为西部和东部V3分区。",
            "lineage": [
                {"lineage_id": "L-HZ-V3-SPLIT-01", "from_partition_id": "P_HZ_V2", "to_partition_id": "P_HZ_V3_WEST", "strategy": "SPLIT"},
                {"lineage_id": "L-HZ-V3-SPLIT-01", "from_partition_id": "P_HZ_V2", "to_partition_id": "P_HZ_V3_EAST", "strategy": "SPLIT"},
            ],
            "affected_partition_ids": ["P_HZ_V2", "P_HZ_V3_WEST", "P_HZ_V3_EAST"],
        },
        {
            "event_id": "EVT_DICT_ROLLBACK_V3_TO_V2",
            "event_type": "DICTIONARY_ROLLBACK",
            "occurred_at": "2026-07-15T00:00:00+08:00",
            "before_version": 3,
            "after_version": 2,
            "summary": "V3精细年龄段口径存在阻断问题，字典活动指针回退至V2；V3分区不再对新会话可见。",
            "changes": {"rolled_back_version": 3, "restored_version": 2, "invalidated_partition_owners": [3]},
        },
    ]


def _build_sessions() -> list[dict[str, Any]]:
    return [
        {
            "session_id": "S_Q1_V1",
            "title": "Q1季度汇总-字典切换前会话",
            "started_at": "2026-03-31T20:00:00+08:00",
            "bound_version": 1,
            "binding_rule": "SESSION_START_ACTIVE_DICTIONARY_VERSION",
        },
        {
            "session_id": "S_Q1_V2",
            "title": "Q1季度汇总-字典与合并后会话",
            "started_at": "2026-04-03T08:00:00+08:00",
            "bound_version": 2,
            "binding_rule": "SESSION_START_ACTIVE_DICTIONARY_VERSION",
        },
        {
            "session_id": "S_MERGE_CROSS",
            "title": "合并生效跨越会话起点的边界会话",
            "started_at": "2026-04-01T20:00:00+08:00",
            "bound_version": 2,
            "binding_rule": "SESSION_START_ACTIVE_DICTIONARY_VERSION",
        },
        {
            "session_id": "S_JJJ_V1",
            "title": "京津冀参数归一化-V1会话",
            "started_at": "2026-01-15T09:00:00+08:00",
            "bound_version": 1,
            "binding_rule": "SESSION_START_ACTIVE_DICTIONARY_VERSION",
        },
        {
            "session_id": "S_JJJ_V2",
            "title": "京津冀参数归一化-V2会话",
            "started_at": "2026-04-10T09:00:00+08:00",
            "bound_version": 2,
            "binding_rule": "SESSION_START_ACTIVE_DICTIONARY_VERSION",
        },
        {
            "session_id": "S_V3",
            "title": "V3发布后回退前会话",
            "started_at": "2026-07-10T09:00:00+08:00",
            "bound_version": 3,
            "binding_rule": "SESSION_START_ACTIVE_DICTIONARY_VERSION",
        },
        {
            "session_id": "S_ROLLBACK",
            "title": "字典回退后绑定V2会话",
            "started_at": "2026-07-20T10:00:00+08:00",
            "bound_version": 2,
            "binding_rule": "ROLLBACK_ACTIVE_POINTER_RESTORED_TO_V2",
        },
    ]


CORE_SQL = """
SELECT
  inflow_province_code,
  stat_month,
  age_group_code,
  COUNT(*) AS fact_row_count,
  SUM(person_count) AS migration_count
FROM partition_facts
WHERE stat_month IN (:stat_month)
  AND inflow_province_code IN (:inflow_province)
  AND age_group_code IN (:age_group)
GROUP BY inflow_province_code, stat_month, age_group_code
ORDER BY inflow_province_code, stat_month, age_group_code
""".strip()

REASON_SQL = """
SELECT
  inflow_province_code,
  stat_month,
  age_group_code,
  flow_reason,
  COUNT(*) AS fact_row_count,
  SUM(person_count) AS migration_count
FROM partition_facts
WHERE stat_month IN (:stat_month)
  AND inflow_province_code IN (:inflow_province)
  AND age_group_code IN (:age_group)
GROUP BY inflow_province_code, stat_month, age_group_code, flow_reason
ORDER BY inflow_province_code, stat_month, age_group_code, flow_reason
""".strip()

NEW_REASON_COLUMN_SQL = """
SELECT
  inflow_province_code,
  stat_month,
  age_group_code,
  flow_reason_code,
  COUNT(*) AS fact_row_count,
  SUM(person_count) AS migration_count
FROM partition_facts
WHERE stat_month IN (:stat_month)
  AND inflow_province_code IN (:inflow_province)
  AND age_group_code IN (:age_group)
  AND flow_reason_code IN (:flow_reason_code)
GROUP BY inflow_province_code, stat_month, age_group_code, flow_reason_code
ORDER BY inflow_province_code, stat_month, age_group_code, flow_reason_code
""".strip()

ROLLBACK_AGE_SQL = """
SELECT
  inflow_province_code,
  stat_month,
  age_group_code,
  age_band_code,
  COUNT(*) AS fact_row_count,
  SUM(person_count) AS migration_count
FROM partition_facts
WHERE stat_month IN (:stat_month)
  AND inflow_province_code IN (:inflow_province)
  AND age_group_code IN (:age_group)
  AND age_band_code IN (:age_band_code)
GROUP BY inflow_province_code, stat_month, age_group_code, age_band_code
ORDER BY inflow_province_code, stat_month, age_group_code, age_band_code
""".strip()


def _core_parameters(province: Any = "广东省", months: list[str] | None = None,
                     ages: list[str] | None = None) -> dict[str, Any]:
    return {
        "stat_month": months or ["2026-01", "2026-02", "2026-03"],
        "inflow_province": province,
        "age_group": ages or ["AGE_0_17", "AGE_18_34", "AGE_35_59", "AGE_60_PLUS"],
    }


def _core_parameter_fields() -> dict[str, str]:
    return {
        "stat_month": "stat_month",
        "inflow_province": "inflow_province_code",
        "age_group": "age_group_code",
    }


def _metrics() -> list[dict[str, str]]:
    return [
        {"name": "fact_row_count", "agg": "COUNT_STAR"},
        {"name": "migration_count", "agg": "SUM", "column": "person_count"},
    ]


def _build_queries() -> dict[str, Any]:
    queries = [
        {
            "query_id": "Q_CORE",
            "title": "季度跨省流动：流入省份、统计月份、年龄段聚合",
            "sql": CORE_SQL,
            "parameters": _core_parameters(),
            "parameter_fields": _core_parameter_fields(),
            "group_by": ["inflow_province_code", "stat_month", "age_group_code"],
            "metrics": _metrics(),
            "required_dimensions": ["inflow_province_code", "stat_month", "age_group_code"],
        },
        {
            "query_id": "Q_REASON_BREAKDOWN",
            "title": "核心三维度加流动原因编码的口径对比查询",
            "sql": REASON_SQL,
            "parameters": _core_parameters(),
            "parameter_fields": _core_parameter_fields(),
            "group_by": ["inflow_province_code", "stat_month", "age_group_code", "flow_reason"],
            "metrics": _metrics(),
            "required_dimensions": ["inflow_province_code", "stat_month", "age_group_code", "flow_reason"],
        },
        {
            "query_id": "Q_NEW_REASON_COLUMN",
            "title": "引用V2新增标准化流动原因列的查询",
            "sql": NEW_REASON_COLUMN_SQL,
            "parameters": {
                **_core_parameters(),
                "flow_reason_code": ["RR_RETURN"],
            },
            "parameter_fields": {
                **_core_parameter_fields(),
                "flow_reason_code": "flow_reason_code",
            },
            "group_by": ["inflow_province_code", "stat_month", "age_group_code", "flow_reason_code"],
            "metrics": _metrics(),
            "required_dimensions": ["inflow_province_code", "stat_month", "age_group_code", "flow_reason_code"],
        },
        {
            "query_id": "Q_ROLLBACK_AGE_BAND",
            "title": "回退后引用V3新增精细年龄段列的查询",
            "sql": ROLLBACK_AGE_SQL,
            "parameters": {
                "stat_month": ["2026-07"],
                "inflow_province": "浙江省",
                "age_group": ["AGE_0_17", "AGE_18_34", "AGE_35_59", "AGE_60_PLUS"],
                "age_band_code": ["AB_0_17", "AB_18_24", "AB_25_34", "AB_35_59", "AB_60_PLUS"],
            },
            "parameter_fields": {
                "stat_month": "stat_month",
                "inflow_province": "inflow_province_code",
                "age_group": "age_group_code",
                "age_band_code": "age_band_code",
            },
            "group_by": ["inflow_province_code", "stat_month", "age_group_code", "age_band_code"],
            "metrics": _metrics(),
            "required_dimensions": ["inflow_province_code", "stat_month", "age_group_code", "age_band_code"],
        },
        {
            "query_id": "Q_PARAM_JJJ",
            "title": "京津冀省份写法在V1大区码与V2省码展开间归一化对比",
            "sql": CORE_SQL,
            "parameters": _core_parameters(province="京津冀"),
            "parameter_fields": _core_parameter_fields(),
            "group_by": ["inflow_province_code", "stat_month", "age_group_code"],
            "metrics": _metrics(),
            "required_dimensions": ["inflow_province_code", "stat_month", "age_group_code"],
        },
        {
            "query_id": "Q_PARAM_BAD_PROVINCE",
            "title": "省份参数无法归一化的确定性失败样本",
            "sql": CORE_SQL,
            "parameters": _core_parameters(province="未知省份-X"),
            "parameter_fields": _core_parameter_fields(),
            "group_by": ["inflow_province_code", "stat_month", "age_group_code"],
            "metrics": _metrics(),
            "required_dimensions": ["inflow_province_code", "stat_month", "age_group_code"],
        },
        {
            "query_id": "Q_PARAM_BAD_MONTH",
            "title": "月份参数超出编码域的确定性失败样本",
            "sql": CORE_SQL,
            "parameters": _core_parameters(months=["2026-13"]),
            "parameter_fields": _core_parameter_fields(),
            "group_by": ["inflow_province_code", "stat_month", "age_group_code"],
            "metrics": _metrics(),
            "required_dimensions": ["inflow_province_code", "stat_month", "age_group_code"],
        },
    ]

    cases = [
        {"case_id": "CASE_CORE_V1", "query_id": "Q_CORE", "session_id": "S_Q1_V1", "scenario": "核心查询-切换前V1"},
        {"case_id": "CASE_CORE_V2", "query_id": "Q_CORE", "session_id": "S_Q1_V2", "scenario": "核心查询-切换后V2"},
        {"case_id": "CASE_REASON_V1", "query_id": "Q_REASON_BREAKDOWN", "session_id": "S_Q1_V1", "scenario": "原因分解-切换前V1"},
        {"case_id": "CASE_REASON_V2", "query_id": "Q_REASON_BREAKDOWN", "session_id": "S_Q1_V2", "scenario": "原因分解-切换后V2"},
        {"case_id": "CASE_NEW_COL_V1", "query_id": "Q_NEW_REASON_COLUMN", "session_id": "S_Q1_V1", "scenario": "新增列在V1未定义"},
        {"case_id": "CASE_NEW_COL_V2", "query_id": "Q_NEW_REASON_COLUMN", "session_id": "S_Q1_V2", "scenario": "新增列在V2可解析"},
        {"case_id": "CASE_MERGE_CROSS", "query_id": "Q_CORE", "session_id": "S_MERGE_CROSS", "scenario": "合并生效跨越会话起点"},
        {"case_id": "CASE_ROLLBACK_COL", "query_id": "Q_ROLLBACK_AGE_BAND", "session_id": "S_ROLLBACK", "scenario": "回退后引用V3新增列"},
        {"case_id": "CASE_V3_AGE", "query_id": "Q_ROLLBACK_AGE_BAND", "session_id": "S_V3", "scenario": "回退前V3查询成功"},
        {"case_id": "CASE_ROLLBACK_VIS", "query_id": "Q_CORE", "session_id": "S_ROLLBACK", "scenario": "回退后分区可见性裁剪"},
        {"case_id": "CASE_PARAM_BAD_PROV", "query_id": "Q_PARAM_BAD_PROVINCE", "session_id": "S_Q1_V1", "scenario": "省份归一化失败"},
        {"case_id": "CASE_PARAM_BAD_MONTH", "query_id": "Q_PARAM_BAD_MONTH", "session_id": "S_Q1_V1", "scenario": "月份归一化失败"},
        {"case_id": "CASE_JJJ_V1", "query_id": "Q_PARAM_JJJ", "session_id": "S_JJJ_V1", "scenario": "京津冀旧大区码"},
        {"case_id": "CASE_JJJ_V2", "query_id": "Q_PARAM_JJJ", "session_id": "S_JJJ_V2", "scenario": "京津冀三省码展开"},
    ]

    comparisons = [
        {
            "comparison_id": "CMP_CORE_CUTOVER",
            "title": "核心季度查询：字典新增编码与广佛合并的逐分区归因",
            "query_id": "Q_CORE",
            "before_case_id": "CASE_CORE_V1",
            "after_case_id": "CASE_CORE_V2",
            "event_ids": ["EVT_DICT_V2_PUBLISHED", "EVT_MERGE_GZFS"],
            "metric": "migration_count",
        },
        {
            "comparison_id": "CMP_REASON_CUTOVER",
            "title": "流动原因分解：新增RETURN编码与合并迁移归因",
            "query_id": "Q_REASON_BREAKDOWN",
            "before_case_id": "CASE_REASON_V1",
            "after_case_id": "CASE_REASON_V2",
            "event_ids": ["EVT_DICT_V2_PUBLISHED", "EVT_MERGE_GZFS"],
            "metric": "migration_count",
        },
        {
            "comparison_id": "CMP_JJJ_NORMALIZE",
            "title": "京津冀参数归一化口径差异逐分区归因",
            "query_id": "Q_PARAM_JJJ",
            "before_case_id": "CASE_JJJ_V1",
            "after_case_id": "CASE_JJJ_V2",
            "event_ids": ["EVT_DICT_V2_PUBLISHED"],
            "metric": "migration_count",
        },
    ]

    return {"queries": queries, "cases": cases, "comparisons": comparisons}


def _split_integer(total: int, weights: list[int]) -> list[int]:
    raw = [total * weight / sum(weights) for weight in weights]
    floors = [int(value) for value in raw]
    remainder = total - sum(floors)
    fractions = sorted(
        range(len(weights)),
        key=lambda index: raw[index] - floors[index],
        reverse=True,
    )
    for index in fractions[:remainder]:
        floors[index] += 1
    return floors


def _build_facts(rows_by_partition: dict[str, list[dict[str, Any]]], rng: random.Random) -> None:
    age_codes = ["AGE_0_17", "AGE_18_34", "AGE_35_59", "AGE_60_PLUS"]
    reason_codes = ["JOB", "STUDY", "FAMILY", "OTHER"]
    reason_code_map = {
        "JOB": "RR_JOB",
        "STUDY": "RR_STUDY",
        "FAMILY": "RR_FAMILY",
        "OTHER": "RR_OTHER",
        "RETURN": "RR_RETURN",
    }
    q1_v1_months = ["2026-01", "2026-02", "2026-03"]
    q1_v2_months = ["202601", "202602", "202603"]
    month_v1_to_v2 = dict(zip(q1_v1_months, q1_v2_months))

    source_cells: dict[tuple[str, str, str, str], int] = {}
    for partition_id, low, high in [("P_GZ_V1", 2, 9), ("P_FS_V1", 1, 7)]:
        for month in q1_v1_months:
            for age in age_codes:
                for reason in reason_codes:
                    count = rng.randint(low, high)
                    rows_by_partition[partition_id].append(
                        {
                            "partition_id": partition_id,
                            "source_partition_id": partition_id,
                            "lineage_id": None,
                            "inflow_province_code": "440000",
                            "stat_month": month,
                            "age_group_code": age,
                            "flow_reason": reason,
                            "person_count": count,
                            "source_person_count": count,
                            "provenance_tag": "BASELINE_V1",
                            "event_cohort": "2026Q1",
                        }
                    )
                    source_cells[(partition_id, month, age, reason)] = count

    for (source_partition, month, age, reason), count in source_cells.items():
        rows_by_partition["P_GZFS_V2"].append(
            {
                "partition_id": "P_GZFS_V2",
                "source_partition_id": source_partition,
                "lineage_id": "L-MERGE-GZFS-01",
                "inflow_province_code": "440000",
                "stat_month": month_v1_to_v2[month],
                "age_group_code": age,
                "flow_reason": reason,
                "flow_reason_code": reason_code_map[reason],
                "person_count": count,
                "source_person_count": count,
                "provenance_tag": "MERGED_MIGRATION",
                "event_cohort": "2026Q1",
            }
        )

    for month in q1_v2_months:
        for age in age_codes:
            count = rng.randint(1, 6)
            rows_by_partition["P_GZFS_V2"].append(
                {
                    "partition_id": "P_GZFS_V2",
                    "source_partition_id": None,
                    "lineage_id": None,
                    "inflow_province_code": "440000",
                    "stat_month": month,
                    "age_group_code": age,
                    "flow_reason": "RETURN",
                    "flow_reason_code": "RR_RETURN",
                    "person_count": count,
                    "source_person_count": None,
                    "provenance_tag": "NEW_REASON_CODE",
                    "event_cohort": "2026Q1",
                }
            )

    jjj_cells: list[tuple[str, str, str, int]] = []
    for month in q1_v1_months:
        for age in age_codes:
            for reason in reason_codes:
                count = rng.randint(3, 10)
                rows_by_partition["P_JJJ_REGION_V1"].append(
                    {
                        "partition_id": "P_JJJ_REGION_V1",
                        "source_partition_id": "P_JJJ_REGION_V1",
                        "lineage_id": None,
                        "inflow_province_code": "JJJ",
                        "stat_month": month,
                        "age_group_code": age,
                        "flow_reason": reason,
                        "person_count": count,
                        "source_person_count": count,
                        "provenance_tag": "BASELINE_REGION_CODE_V1",
                        "event_cohort": "2026Q1",
                    }
                )
                jjj_cells.append((month, age, reason, count))

    target_provinces = ["110000", "120000", "130000"]
    target_partitions = ["P_BJ_V2", "P_TJ_V2", "P_HEB_V2"]
    for month, age, reason, total in jjj_cells:
        allocations = _split_integer(total, [5, 3, 2])
        for partition_id, province_code, allocated in zip(target_partitions, target_provinces, allocations):
            if allocated <= 0:
                continue
            rows_by_partition[partition_id].append(
                {
                    "partition_id": partition_id,
                    "source_partition_id": "P_JJJ_REGION_V1",
                    "lineage_id": "L-PARAM-JJJ",
                    "inflow_province_code": province_code,
                    "stat_month": month_v1_to_v2[month],
                    "age_group_code": age,
                    "flow_reason": reason,
                    "flow_reason_code": reason_code_map[reason],
                    "person_count": allocated,
                    "source_person_count": total,
                    "provenance_tag": "PARAM_NORMALIZATION_SPLIT",
                    "event_cohort": "2026Q1",
                }
            )

    generic_profiles = [
        ("P_BJ_V1", "110000", q1_v1_months, False, 1, 6),
        ("P_SH_V1", "310000", q1_v1_months, False, 1, 5),
        ("P_SH_V2", "310000", q1_v2_months, True, 1, 5),
    ]
    for partition_id, province_code, months, has_standard_reason, low, high in generic_profiles:
        for month in months:
            for age in age_codes:
                for reason in reason_codes:
                    row = {
                        "partition_id": partition_id,
                        "source_partition_id": partition_id,
                        "lineage_id": None,
                        "inflow_province_code": province_code,
                        "stat_month": month,
                        "age_group_code": age,
                        "flow_reason": reason,
                        "person_count": rng.randint(low, high),
                        "source_person_count": None,
                        "provenance_tag": "GENERIC_SAMPLE",
                        "event_cohort": "2026Q1",
                    }
                    if has_standard_reason:
                        row["flow_reason_code"] = reason_code_map[reason]
                    rows_by_partition[partition_id].append(row)

    for month, cohort in [("202604", "2026Q2"), ("202607", "2026Q3")]:
        for age in age_codes:
            for reason in reason_codes:
                rows_by_partition["P_HZ_V2"].append(
                    {
                        "partition_id": "P_HZ_V2",
                        "source_partition_id": "P_HZ_V2",
                        "lineage_id": None,
                        "inflow_province_code": "330000",
                        "stat_month": month,
                        "age_group_code": age,
                        "flow_reason": reason,
                        "flow_reason_code": reason_code_map[reason],
                        "person_count": rng.randint(1, 4),
                        "source_person_count": None,
                        "provenance_tag": "HZ_V2_ACTIVE_SAMPLE",
                        "event_cohort": cohort,
                    }
                )

    band_profiles = [
        ("AB_0_17", "AGE_0_17"),
        ("AB_18_24", "AGE_18_34"),
        ("AB_25_34", "AGE_18_34"),
        ("AB_35_59", "AGE_35_59"),
        ("AB_60_PLUS", "AGE_60_PLUS"),
    ]
    for partition_id in ["P_HZ_V3_WEST", "P_HZ_V3_EAST"]:
        for band, age in band_profiles:
            for reason in reason_codes:
                rows_by_partition[partition_id].append(
                    {
                        "partition_id": partition_id,
                        "source_partition_id": "P_HZ_V2",
                        "lineage_id": "L-HZ-V3-SPLIT-01",
                        "inflow_province_code": "330000",
                        "stat_month": "202607",
                        "age_group_code": age,
                        "age_band_code": band,
                        "flow_reason": reason,
                        "flow_reason_code": reason_code_map[reason],
                        "person_count": rng.randint(1, 5),
                        "source_person_count": None,
                        "provenance_tag": "HZ_V3_SPLIT_SAMPLE",
                        "event_cohort": "2026Q3",
                    }
                )

    rows_by_partition["P_PLANNED_V3_FUTURE"].append(
        {
            "partition_id": "P_PLANNED_V3_FUTURE",
            "source_partition_id": None,
            "lineage_id": None,
            "inflow_province_code": "330000",
            "stat_month": "202608",
            "age_group_code": "AGE_18_34",
            "age_band_code": "AB_25_34",
            "flow_reason": "JOB",
            "flow_reason_code": "RR_JOB",
            "person_count": 7,
            "source_person_count": None,
            "provenance_tag": "PLANNED_FUTURE_SAMPLE",
            "event_cohort": "2026Q3",
        }
    )


def _build_ground_truth(partitions: list[dict[str, Any]], queries_doc: dict[str, Any],
                        rows_by_partition: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    expected_visibility = {
        "S_Q1_V1": {
            "visible": ["P_BJ_V1", "P_FS_V1", "P_GZ_V1", "P_JJJ_REGION_V1", "P_SH_V1"],
            "clipped_reasons": {
                "P_BJ_V2": "CLIP_EFFECTIVE_TIME_AFTER_SESSION_ANCHOR",
                "P_GZFS_V2": "CLIP_EFFECTIVE_TIME_AFTER_SESSION_ANCHOR",
                "P_HEB_V2": "CLIP_EFFECTIVE_TIME_AFTER_SESSION_ANCHOR",
                "P_HZ_V2": "CLIP_EFFECTIVE_TIME_AFTER_SESSION_ANCHOR",
                "P_HZ_V3_EAST": "CLIP_EFFECTIVE_TIME_AFTER_SESSION_ANCHOR",
                "P_HZ_V3_WEST": "CLIP_EFFECTIVE_TIME_AFTER_SESSION_ANCHOR",
                "P_PLANNED_V3_FUTURE": "CLIP_EFFECTIVE_TIME_AFTER_SESSION_ANCHOR",
                "P_SH_V2": "CLIP_EFFECTIVE_TIME_AFTER_SESSION_ANCHOR",
                "P_TJ_V2": "CLIP_EFFECTIVE_TIME_AFTER_SESSION_ANCHOR",
            },
        },
        "S_Q1_V2": {
            "visible": ["P_BJ_V2", "P_GZFS_V2", "P_HEB_V2", "P_HZ_V2", "P_SH_V2", "P_TJ_V2"],
            "clipped_reasons": {
                "P_BJ_V1": "CLIP_DICTIONARY_OWNER_MISMATCH",
                "P_FS_V1": "CLIP_DICTIONARY_OWNER_MISMATCH",
                "P_GZ_V1": "CLIP_DICTIONARY_OWNER_MISMATCH",
                "P_JJJ_REGION_V1": "CLIP_DICTIONARY_OWNER_MISMATCH",
                "P_SH_V1": "CLIP_DICTIONARY_OWNER_MISMATCH",
                "P_HZ_V3_EAST": "CLIP_EFFECTIVE_TIME_AFTER_SESSION_ANCHOR",
                "P_HZ_V3_WEST": "CLIP_EFFECTIVE_TIME_AFTER_SESSION_ANCHOR",
                "P_PLANNED_V3_FUTURE": "CLIP_EFFECTIVE_TIME_AFTER_SESSION_ANCHOR",
            },
        },
        "S_MERGE_CROSS": {
            "visible": ["P_BJ_V2", "P_HEB_V2", "P_HZ_V2", "P_SH_V2", "P_TJ_V2"],
            "clipped_reasons": {
                "P_GZFS_V2": "CLIP_EFFECTIVE_TIME_AFTER_SESSION_ANCHOR",
                "P_BJ_V1": "CLIP_DICTIONARY_OWNER_MISMATCH",
                "P_FS_V1": "CLIP_DICTIONARY_OWNER_MISMATCH",
                "P_GZ_V1": "CLIP_DICTIONARY_OWNER_MISMATCH",
                "P_JJJ_REGION_V1": "CLIP_DICTIONARY_OWNER_MISMATCH",
                "P_SH_V1": "CLIP_DICTIONARY_OWNER_MISMATCH",
                "P_HZ_V3_EAST": "CLIP_EFFECTIVE_TIME_AFTER_SESSION_ANCHOR",
                "P_HZ_V3_WEST": "CLIP_EFFECTIVE_TIME_AFTER_SESSION_ANCHOR",
                "P_PLANNED_V3_FUTURE": "CLIP_EFFECTIVE_TIME_AFTER_SESSION_ANCHOR",
            },
        },
        "S_JJJ_V1": {
            "visible": ["P_BJ_V1", "P_FS_V1", "P_GZ_V1", "P_JJJ_REGION_V1", "P_SH_V1"],
            "clipped_reasons": {
                "P_BJ_V2": "CLIP_EFFECTIVE_TIME_AFTER_SESSION_ANCHOR",
                "P_GZFS_V2": "CLIP_EFFECTIVE_TIME_AFTER_SESSION_ANCHOR",
                "P_HEB_V2": "CLIP_EFFECTIVE_TIME_AFTER_SESSION_ANCHOR",
                "P_HZ_V2": "CLIP_EFFECTIVE_TIME_AFTER_SESSION_ANCHOR",
                "P_HZ_V3_EAST": "CLIP_EFFECTIVE_TIME_AFTER_SESSION_ANCHOR",
                "P_HZ_V3_WEST": "CLIP_EFFECTIVE_TIME_AFTER_SESSION_ANCHOR",
                "P_PLANNED_V3_FUTURE": "CLIP_EFFECTIVE_TIME_AFTER_SESSION_ANCHOR",
                "P_SH_V2": "CLIP_EFFECTIVE_TIME_AFTER_SESSION_ANCHOR",
                "P_TJ_V2": "CLIP_EFFECTIVE_TIME_AFTER_SESSION_ANCHOR",
            },
        },
        "S_JJJ_V2": {
            "visible": ["P_BJ_V2", "P_GZFS_V2", "P_HEB_V2", "P_HZ_V2", "P_SH_V2", "P_TJ_V2"],
            "clipped_reasons": {
                "P_BJ_V1": "CLIP_DICTIONARY_OWNER_MISMATCH",
                "P_FS_V1": "CLIP_DICTIONARY_OWNER_MISMATCH",
                "P_GZ_V1": "CLIP_DICTIONARY_OWNER_MISMATCH",
                "P_JJJ_REGION_V1": "CLIP_DICTIONARY_OWNER_MISMATCH",
                "P_SH_V1": "CLIP_DICTIONARY_OWNER_MISMATCH",
                "P_HZ_V3_EAST": "CLIP_EFFECTIVE_TIME_AFTER_SESSION_ANCHOR",
                "P_HZ_V3_WEST": "CLIP_EFFECTIVE_TIME_AFTER_SESSION_ANCHOR",
                "P_PLANNED_V3_FUTURE": "CLIP_EFFECTIVE_TIME_AFTER_SESSION_ANCHOR",
            },
        },
        "S_V3": {
            "visible": ["P_HZ_V3_EAST", "P_HZ_V3_WEST"],
            "clipped_reasons": {
                "P_BJ_V1": "CLIP_DICTIONARY_OWNER_MISMATCH",
                "P_FS_V1": "CLIP_DICTIONARY_OWNER_MISMATCH",
                "P_GZ_V1": "CLIP_DICTIONARY_OWNER_MISMATCH",
                "P_JJJ_REGION_V1": "CLIP_DICTIONARY_OWNER_MISMATCH",
                "P_SH_V1": "CLIP_DICTIONARY_OWNER_MISMATCH",
                "P_BJ_V2": "CLIP_DICTIONARY_OWNER_MISMATCH",
                "P_GZFS_V2": "CLIP_DICTIONARY_OWNER_MISMATCH",
                "P_HEB_V2": "CLIP_DICTIONARY_OWNER_MISMATCH",
                "P_HZ_V2": "CLIP_DICTIONARY_OWNER_MISMATCH",
                "P_SH_V2": "CLIP_DICTIONARY_OWNER_MISMATCH",
                "P_TJ_V2": "CLIP_DICTIONARY_OWNER_MISMATCH",
                "P_PLANNED_V3_FUTURE": "CLIP_EFFECTIVE_TIME_AFTER_SESSION_ANCHOR",
            },
        },
        "S_ROLLBACK": {
            "visible": ["P_BJ_V2", "P_GZFS_V2", "P_HEB_V2", "P_HZ_V2", "P_SH_V2", "P_TJ_V2"],
            "clipped_reasons": {
                "P_BJ_V1": "CLIP_DICTIONARY_OWNER_MISMATCH",
                "P_FS_V1": "CLIP_DICTIONARY_OWNER_MISMATCH",
                "P_GZ_V1": "CLIP_DICTIONARY_OWNER_MISMATCH",
                "P_JJJ_REGION_V1": "CLIP_DICTIONARY_OWNER_MISMATCH",
                "P_SH_V1": "CLIP_DICTIONARY_OWNER_MISMATCH",
                "P_HZ_V3_EAST": "CLIP_DICTIONARY_OWNER_MISMATCH",
                "P_HZ_V3_WEST": "CLIP_DICTIONARY_OWNER_MISMATCH",
                "P_PLANNED_V3_FUTURE": "CLIP_EFFECTIVE_TIME_AFTER_SESSION_ANCHOR",
            },
        },
    }

    error_truth = {
        "CASE_NEW_COL_V1": {
            "status": "ERROR",
            "error_code": "E_COL_UNDEFINED",
            "column": "flow_reason_code",
            "version": 1,
        },
        "CASE_ROLLBACK_COL": {
            "status": "ERROR",
            "error_code": "E_COL_UNDEFINED",
            "column": "age_band_code",
            "version": 2,
        },
        "CASE_PARAM_BAD_PROV": {
            "status": "ERROR",
            "error_code": "E_PARAM_NORMALIZE",
            "field": "inflow_province",
            "column": "inflow_province_code",
            "raw": "未知省份-X",
            "version": 1,
        },
        "CASE_PARAM_BAD_MONTH": {
            "status": "ERROR",
            "error_code": "E_PARAM_NORMALIZE",
            "field": "stat_month",
            "column": "stat_month",
            "raw": "2026-13",
            "version": 1,
        },
    }

    column_truth = {
        "Q_CORE": {
            "referenced_columns": ["inflow_province_code", "stat_month", "age_group_code", "person_count"],
            "undefined_by_version": {},
        },
        "Q_REASON_BREAKDOWN": {
            "referenced_columns": ["inflow_province_code", "stat_month", "age_group_code", "flow_reason", "person_count"],
            "undefined_by_version": {},
        },
        "Q_NEW_REASON_COLUMN": {
            "referenced_columns": ["inflow_province_code", "stat_month", "age_group_code", "flow_reason_code", "person_count"],
            "undefined_by_version": {"1": ["flow_reason_code"], "2": [], "3": []},
        },
        "Q_ROLLBACK_AGE_BAND": {
            "referenced_columns": ["inflow_province_code", "stat_month", "age_group_code", "age_band_code", "person_count"],
            "undefined_by_version": {"1": ["age_band_code"], "2": ["age_band_code"], "3": []},
        },
        "Q_PARAM_JJJ": {
            "referenced_columns": ["inflow_province_code", "stat_month", "age_group_code", "person_count"],
            "undefined_by_version": {},
        },
        "Q_PARAM_BAD_PROVINCE": {
            "referenced_columns": ["inflow_province_code", "stat_month", "age_group_code", "person_count"],
            "undefined_by_version": {},
        },
        "Q_PARAM_BAD_MONTH": {
            "referenced_columns": ["inflow_province_code", "stat_month", "age_group_code", "person_count"],
            "undefined_by_version": {},
        },
    }

    def partition_total(partition_id: str) -> int:
        return sum(int(row["person_count"]) for row in rows_by_partition[partition_id])

    comparison_truth = [
        {
            "comparison_id": "CMP_CORE_CUTOVER",
            "metric": "migration_count",
            "expected_before_total": partition_total("P_GZ_V1") + partition_total("P_FS_V1"),
            "expected_after_total": partition_total("P_GZFS_V2"),
            "expected_delta": partition_total("P_GZFS_V2") - partition_total("P_GZ_V1") - partition_total("P_FS_V1"),
            "expected_reason_categories": [
                "PARTITION_MERGE_ROW_MIGRATION",
                "NEW_CODE_CALIBER",
            ],
            "expected_added_code_delta": sum(
                int(row["person_count"])
                for row in rows_by_partition["P_GZFS_V2"]
                if row.get("flow_reason") == "RETURN"
            ),
        },
        {
            "comparison_id": "CMP_REASON_CUTOVER",
            "metric": "migration_count",
            "expected_before_total": partition_total("P_GZ_V1") + partition_total("P_FS_V1"),
            "expected_after_total": partition_total("P_GZFS_V2"),
            "expected_delta": partition_total("P_GZFS_V2") - partition_total("P_GZ_V1") - partition_total("P_FS_V1"),
            "expected_reason_categories": [
                "PARTITION_MERGE_ROW_MIGRATION",
                "NEW_CODE_CALIBER",
            ],
            "expected_added_code_delta": sum(
                int(row["person_count"])
                for row in rows_by_partition["P_GZFS_V2"]
                if row.get("flow_reason") == "RETURN"
            ),
        },
        {
            "comparison_id": "CMP_JJJ_NORMALIZE",
            "metric": "migration_count",
            "expected_before_total": partition_total("P_JJJ_REGION_V1"),
            "expected_after_total": partition_total("P_BJ_V2")
            + partition_total("P_TJ_V2")
            + partition_total("P_HEB_V2"),
            "expected_delta": partition_total("P_BJ_V2")
            + partition_total("P_TJ_V2")
            + partition_total("P_HEB_V2")
            - partition_total("P_JJJ_REGION_V1"),
            "expected_reason_categories": ["PARAM_NORMALIZATION_DIFF"],
        },
    ]

    return {
        "seed": SEED,
        "determinism": "All random counts use random.Random(SEED); logical timestamps and IDs are fixed.",
        "sessions": {session["session_id"]: session["bound_version"] for session in _build_sessions()},
        "expected_visibility": expected_visibility,
        "error_truth": error_truth,
        "column_truth": column_truth,
        "comparison_truth": comparison_truth,
        "queries_doc_case_count": len(queries_doc["cases"]),
        "partition_count": len(partitions),
    }


def generate_all(root: str | Path = "storage", seed: int = SEED) -> dict[str, Any]:
    root = Path(root)
    samples_dir = root / "partition_samples"
    adjudication_dir = root / "adjudication"
    samples_dir.mkdir(parents=True, exist_ok=True)
    adjudication_dir.mkdir(parents=True, exist_ok=True)

    rng = random.Random(seed)
    versions = _build_versions()
    partitions = _build_partitions()
    events = sorted(_build_events(), key=lambda event: (event["occurred_at"], event["event_id"]))
    sessions = _build_sessions()
    queries_doc = _build_queries()

    rows_by_partition: dict[str, list[dict[str, Any]]] = {
        partition["partition_id"]: [] for partition in partitions
    }
    _build_facts(rows_by_partition, rng)

    write_json(root / "dictionary_versions.json", {"seed": seed, "versions": versions})
    write_json(root / "partitions.json", {"seed": seed, "partitions": partitions})
    write_json(root / "events.json", {"seed": seed, "events": events})
    write_json(root / "sessions.json", {"seed": seed, "sessions": sessions})
    write_json(root / "queries.json", {"seed": seed, **queries_doc})

    combined_rows: list[dict[str, Any]] = []
    for partition in sorted(partitions, key=lambda item: item["partition_id"]):
        partition_id = partition["partition_id"]
        rows = sorted(
            rows_by_partition[partition_id],
            key=lambda row: (
                str(row.get("stat_month", "")),
                str(row.get("age_group_code", "")),
                str(row.get("flow_reason", "")),
                str(row.get("age_band_code", "")),
                str(row.get("inflow_province_code", "")),
                str(row.get("source_partition_id") or ""),
            ),
        )
        for index, row in enumerate(rows):
            row["row_id"] = f"F-{len(combined_rows) + index + 1:06d}"
        partition_path = samples_dir / f"{partition_id}.jsonl"
        with partition_path.open("w", encoding="utf-8") as handle:
            for row in rows:
                handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
        combined_rows.extend(rows)

    combined_rows.sort(key=lambda row: row["row_id"])
    with (root / "partition_facts.jsonl").open("w", encoding="utf-8") as handle:
        for row in combined_rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")

    truth = _build_ground_truth(partitions, queries_doc, rows_by_partition)
    write_json(root / "ground_truth.json", truth)

    generated_relative_files = [
        "dictionary_versions.json",
        "partitions.json",
        "events.json",
        "sessions.json",
        "queries.json",
        "ground_truth.json",
        "partition_facts.jsonl",
    ] + [f"partition_samples/{partition['partition_id']}.jsonl" for partition in partitions]

    manifest_files: dict[str, dict[str, Any]] = {}
    for relative_path in generated_relative_files:
        path = root / relative_path
        manifest_files[relative_path] = {
            "sha256": sha256_file(path),
            "bytes": path.stat().st_size,
        }

    manifest = {
        "seed": seed,
        "generator": "migration_audit.generator.generate_all",
        "file_count": len(manifest_files),
        "files": manifest_files,
    }
    write_json(root / "generation_manifest.json", manifest)
    return manifest
