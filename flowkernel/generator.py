"""固定种子生成器：跨省流动登记记录 + 混合写法查询模板。

记录数据使用 `random.Random(seed)` 产生，省份按配置权重偏斜、月份在跨度内
均匀分布，并保证每个 省份×月份 叶子分区至少有一行（避免空分区带来的口径歧义）。
查询模板由“归一分支覆盖矩阵 + 种子随机组合”两部分构成，覆盖全部月份/省份/
年龄段归一分支以及合法/非法参数混合写法。产物写入 JSONL/JSON 与 SQLite。
"""

from __future__ import annotations

import json
import random
from dataclasses import asdict
from typing import Any

from .config import GeneratorConfig


def weighted_choice(rng: random.Random, items: list[Any], weights: list[int]) -> Any:
    return rng.choices(items, weights=weights, k=1)[0]


def generate_records(cfg: GeneratorConfig) -> list[dict[str, Any]]:
    rng = random.Random(cfg.seed)
    months = cfg.month_values()
    province_items = cfg.provinces
    province_weights = [p.weight for p in province_items]
    band_items = cfg.age_bands
    band_weights = [b.weight for b in band_items]
    person_choices = [1, 2, 3, 4, 6, 8, 12, 18, 25, 40]
    person_weights = [18, 16, 14, 12, 10, 8, 6, 4, 2, 1]

    records: list[dict[str, Any]] = []
    next_id = 1

    def make_record(province, month: int) -> dict[str, Any]:
        nonlocal next_id
        band = weighted_choice(rng, band_items, band_weights)
        if band.max_age >= 999:
            age = rng.randint(band.min_age, 89)
        else:
            age = rng.randint(band.min_age, band.max_age)
        person_count = weighted_choice(rng, person_choices, person_weights)
        record = {
            "id": next_id,
            "province_code": province.code,
            "province_name": province.name,
            "stat_month": month,
            "age": age,
            "age_band": band.key,
            "person_count": person_count,
        }
        next_id += 1
        return record

    # 1) 保证每个两级叶子（省份 × 月份）至少 guarantee_leaf_rows 行。
    for province in province_items:
        for month in months:
            for _ in range(max(1, cfg.guarantee_leaf_rows)):
                records.append(make_record(province, month))

    # 2) 主体偏斜数据：省份分布明显不均，形成分区行数偏斜。
    remaining = max(0, cfg.record_count - len(records))
    for _ in range(remaining):
        province = weighted_choice(rng, province_items, province_weights)
        month = rng.choice(months)
        records.append(make_record(province, month))

    records.sort(key=lambda r: r["id"])
    return records


def _curated_template_specs() -> list[dict[str, Any]]:
    """归一分支覆盖矩阵：每条模板固定覆盖若干分支或回退业务码。"""
    return [
        {
            "query_id": "Q001",
            "template_name": "广东省_ dash 字符串月份_等值",
            "description": "省份全称 + 2023-07 横杠字符串月份，无年龄段过滤",
            "params": {"province": "广东省", "month": "2023-07"},
            "tags": ["province_full_name", "month_dash_string", "eq"],
        },
        {
            "query_id": "Q002",
            "template_name": "浙江简称_整数YYYYMM",
            "description": "省份简称 + 整数 202307",
            "params": {"province": "浙江", "month": 202307},
            "tags": ["province_short_name", "month_yyyymm_integer", "eq"],
        },
        {
            "query_id": "Q003",
            "template_name": "广东编码串_数字串月份",
            "description": "两位编码字符串 44 + 纯数字月份串 202305",
            "params": {"province": "44", "month": "202305"},
            "tags": ["province_code_string", "month_yyyymm_digit_string", "eq"],
        },
        {
            "query_id": "Q004",
            "template_name": "广东编码整数_裸月份7",
            "description": "整数省份编码 44 + 裸整数月份 7（按配置默认年 2023 折算为 202307）",
            "params": {"province": 44, "month": 7},
            "tags": ["province_code_integer", "month_bare_integer_default_year", "eq"],
        },
        {
            "query_id": "Q005",
            "template_name": "广西全称_横杠月份",
            "description": "自治区全称 广西壮族自治区 + 2023-03",
            "params": {"province": "广西壮族自治区", "month": "2023-03"},
            "tags": ["province_full_name", "month_dash_string", "eq"],
        },
        {
            "query_id": "Q006",
            "template_name": "广西简称_斜杠月份",
            "description": "简称 广西 + 2023/04 斜杠写法",
            "params": {"province": "广西", "month": "2023/04"},
            "tags": ["province_short_name", "month_slash_string", "eq"],
        },
        {
            "query_id": "Q007",
            "template_name": "上海全称_中文月份",
            "description": "直辖市全称 上海市 + 2023年5月 中文写法",
            "params": {"province": "上海市", "month": "2023年5月"},
            "tags": ["province_full_name", "month_cn_string", "eq"],
        },
        {
            "query_id": "Q008",
            "template_name": "北京简称_点分月份",
            "description": "简称 北京 + 2023.06 点分写法",
            "params": {"province": "北京", "month": "2023.06"},
            "tags": ["province_short_name", "month_dot_string", "eq"],
        },
        {
            "query_id": "Q009",
            "template_name": "江苏编码_混合区间",
            "description": "编码 32 + 区间起点横杠串 2023-02、终点整数 202306",
            "params": {"province": "32", "month_start": "2023-02", "month_end": 202306},
            "tags": ["province_code_string", "range", "mixed_forms"],
        },
        {
            "query_id": "Q010",
            "template_name": "四川简称_裸整数区间",
            "description": "简称 四川 + 区间 3..8（裸整数补默认年）到 2023-08",
            "params": {"province": "四川", "month_start": 3, "month_end": "2023-08"},
            "tags": ["province_short_name", "range", "month_bare_integer_default_year"],
        },
        {
            "query_id": "Q011",
            "template_name": "湖北全称_月份_年龄段键",
            "description": "湖北省 + 2023-01 + 年龄段标准键 18-29",
            "params": {"province": "湖北省", "month": "2023-01", "age_band": "18-29"},
            "tags": ["province_full_name", "month_dash_string", "age_band_key"],
        },
        {
            "query_id": "Q012",
            "template_name": "湖南简称_整数月_年龄段标签",
            "description": "湖南 + 整数 202302 + 年龄段中文标签 30-44岁",
            "params": {"province": "湖南", "month": 202302, "age_band": "30-44岁"},
            "tags": ["province_short_name", "month_yyyymm_integer", "age_band_label"],
        },
        {
            "query_id": "Q013",
            "template_name": "山东编码整数_月份_年龄整数",
            "description": "整数编码 37 + 2023-08 + 年龄整数 25（落入 18-29）",
            "params": {"province": 37, "month": "2023-08", "age_band": 25},
            "tags": ["province_code_integer", "month_dash_string", "age_integer"],
        },
        {
            "query_id": "Q014",
            "template_name": "云南简称_月份_60加",
            "description": "云南 + 2023-04 + 60+ 开放年龄段",
            "params": {"province": "云南", "month": "2023-04", "age_band": "60+"},
            "tags": ["province_short_name", "month_dash_string", "age_band_key"],
        },
        {
            "query_id": "Q015",
            "template_name": "陕西编码串_裸月份字符串",
            "description": "编码 61 + 裸月份字符串 \"7\"（补默认年 202307）",
            "params": {"province": "61", "month": "7"},
            "tags": ["province_code_string", "month_bare_digit_string_default_year"],
        },
        {
            "query_id": "Q016",
            "template_name": "全国_单月份",
            "description": "不提供省份（全国口径）+ 2023-05，省份维不裁剪",
            "params": {"month": "2023-05"},
            "tags": ["province_absent", "month_dash_string"],
        },
        {
            "query_id": "Q017",
            "template_name": "广东_全年月份",
            "description": "只提供省份 广东，不提供月份（月份维不裁剪，覆盖跨度内全部月）",
            "params": {"province": "广东"},
            "tags": ["province_short_name", "month_absent"],
        },
        {
            "query_id": "Q018",
            "template_name": "全国_全年_青年段",
            "description": "省份与月份均缺省，仅按 18-29 年龄段聚合全量",
            "params": {"age_band": "18-29"},
            "tags": ["province_absent", "month_absent", "age_band_key"],
        },
        {
            "query_id": "Q019",
            "template_name": "广东_全跨度整数区间",
            "description": "广东 + 区间 202301..202308 覆盖整个月份跨度",
            "params": {"province": "44", "month_start": 202301, "month_end": 202308},
            "tags": ["province_code_string", "range_full_span"],
        },
        {
            "query_id": "Q020",
            "template_name": "非法月份_13月",
            "description": "月份写成 2023-13（13 月非法），必须 E_PARAM_UNNORMALIZED 回退全扫",
            "params": {"month": "2023-13"},
            "tags": ["fallback", "E_PARAM_UNNORMALIZED", "month_invalid"],
        },
        {
            "query_id": "Q021",
            "template_name": "非法月份_无法识别文本",
            "description": "月份为任意非标准文本，归一失败回退全扫",
            "params": {"month": "二〇二三年七月"},
            "tags": ["fallback", "E_PARAM_UNNORMALIZED", "month_invalid"],
        },
        {
            "query_id": "Q022",
            "template_name": "非法月份_整数202313",
            "description": "整数 YYYYMM 中月份为 13，归一失败回退全扫",
            "params": {"month": 202313},
            "tags": ["fallback", "E_PARAM_UNNORMALIZED", "month_invalid"],
        },
        {
            "query_id": "Q023",
            "template_name": "未知省份_错误全称",
            "description": "省份写法无法匹配任何全称/简称/编码，E_PROVINCE_UNKNOWN 回退全扫",
            "params": {"province": "广东省份"},
            "tags": ["fallback", "E_PROVINCE_UNKNOWN", "province_unknown"],
        },
        {
            "query_id": "Q024",
            "template_name": "未知省份_编码99",
            "description": "两位编码 99 不在分区描述表，E_PROVINCE_UNKNOWN 回退全扫",
            "params": {"province": 99},
            "tags": ["fallback", "E_PROVINCE_UNKNOWN", "province_unknown"],
        },
        {
            "query_id": "Q025",
            "template_name": "合法省份_区间端点非法",
            "description": "省份 44 可归一，但区间终点 2023-13 非法；整体安全回退全分区扫描，已成功的省份条件仍参与聚合",
            "params": {"province": "44", "month_start": "2023-02", "month_end": "2023-13"},
            "tags": ["fallback", "E_PARAM_UNNORMALIZED", "range_endpoint_invalid", "partial_condition"],
        },
        {
            "query_id": "Q026",
            "template_name": "非法裸月份_13",
            "description": "裸整数 13 超出 1..12 且不构成合法 YYYYMM，归一失败回退全扫",
            "params": {"month": 13},
            "tags": ["fallback", "E_PARAM_UNNORMALIZED", "month_invalid"],
        },
    ]


_RANDOM_PROVINCE_FORMS = ["full", "short", "code_str", "code_int"]
_RANDOM_MONTH_FORMS = ["dash", "digits", "int_ym", "slash", "bare_int", "cn"]
_RANDOM_AGE_FORMS = [None, None, "18-29", "30-44岁", 25, "60+"]


def build_templates(cfg: GeneratorConfig) -> list[dict[str, Any]]:
    """产出查询模板：固定覆盖矩阵 + 种子随机的合法组合补足 template_count。"""
    templates = _curated_template_specs()
    template_rng = random.Random(cfg.seed ^ 0x5EED_1234)
    provinces = cfg.provinces
    months = cfg.month_values()
    seq = len(templates)
    while len(templates) < cfg.template_count:
        seq += 1
        province = template_rng.choice(provinces)
        month_ym = template_rng.choice(months)
        year, month = divmod(month_ym, 100)
        p_form = template_rng.choice(_RANDOM_PROVINCE_FORMS)
        m_form = template_rng.choice(_RANDOM_MONTH_FORMS)
        age_form = template_rng.choice(_RANDOM_AGE_FORMS)

        if p_form == "full":
            province_param: Any = province.name
            p_tag = "province_full_name"
        elif p_form == "short":
            province_param = province.short
            p_tag = "province_short_name"
        elif p_form == "code_str":
            province_param = province.code
            p_tag = "province_code_string"
        else:
            province_param = int(province.code)
            p_tag = "province_code_integer"

        if m_form == "dash":
            month_param: Any = f"{year}-{month:02d}"
            m_tag = "month_dash_string"
        elif m_form == "digits":
            month_param = str(month_ym)
            m_tag = "month_yyyymm_digit_string"
        elif m_form == "int_ym":
            month_param = month_ym
            m_tag = "month_yyyymm_integer"
        elif m_form == "slash":
            month_param = f"{year}/{month:02d}"
            m_tag = "month_slash_string"
        elif m_form == "bare_int":
            month_param = month
            m_tag = "month_bare_integer_default_year"
        else:
            month_param = f"{year}年{month}月"
            m_tag = "month_cn_string"

        params: dict[str, Any] = {"province": province_param, "month": month_param}
        if age_form is not None:
            params["age_band"] = age_form
        templates.append({
            "query_id": f"Q{seq:03d}",
            "template_name": f"种子随机模板_{p_tag}_{m_tag}",
            "description": "固定种子随机生成的合法写法组合，用于重复复现归一分支与裁剪等价核验",
            "params": params,
            "tags": ["seeded_random", p_tag, m_tag],
        })
    return templates


def write_records_jsonl(records: list[dict[str, Any]], path: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")


def write_templates_json(templates: list[dict[str, Any]], cfg: GeneratorConfig) -> Any:
    payload = {
        "generator": "flowkernel.generator",
        "seed": cfg.seed,
        "default_bare_month_year": cfg.default_bare_month_year,
        "month_span": {"start": cfg.month_start, "end": cfg.month_end},
        "template_count": len(templates),
        "templates": templates,
    }
    cfg.templates_file.parent.mkdir(parents=True, exist_ok=True)
    cfg.templates_file.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )
    return cfg.templates_file


def config_snapshot(cfg: GeneratorConfig) -> dict[str, Any]:
    return {"seed": cfg.seed, "config": cfg.to_json()}
