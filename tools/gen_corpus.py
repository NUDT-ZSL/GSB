#!/usr/bin/env python3
"""冰川监测站批次包固定种子生成器（可重复取得的“本地监测站数据”）。

按 docs/SPEC.md 的契约生成：
  config.json / windows.json / weight_rules.json / weight_rules.txt / records.jsonl
edge 剖面额外生成 edge_expectations.json（curated 边界/零权/极端权重样本的生成期预期）。

用法：
  python3 tools/gen_corpus.py --root build/corpus/base --profile base
  python3 tools/gen_corpus.py --root /tmp/glacier-edge --profile edge --seed 20261209
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
from typing import Any

GENERATOR_VERSION = "glacier-gen-v1"
SEED_DEFAULT = 20261209

# 2026-06-01T00:00:00Z（纪元秒），消融季 92 天。
SEASON_START = 1780272000
SEASON_DAYS = 92
DAY_S = 86400
SEASON_S = SEASON_DAYS * DAY_S
SEASON_END = SEASON_START + SEASON_S

PROFILES: dict[str, dict[str, Any]] = {
    # 第 2 条测量的基准规模（记录数 / 区段数）。
    "base": {"records": 120_000, "segments": 128, "seed": SEED_DEFAULT, "kind": "normal"},
    # 边界 + 零权重 + 跨数量级极端权重剖面（含 curated 块与较大随机主体）。
    "edge": {"records": 80_000, "segments": 128, "seed": SEED_DEFAULT + 1, "kind": "edge"},
    # 第 8 条：记录数与区段数同时 ×3。
    "scale3x": {"records": 360_000, "segments": 384, "seed": SEED_DEFAULT + 2, "kind": "normal"},
    # 第 4 条：记录数 ×4 的内存规模。
    "mem4x": {"records": 480_000, "segments": 128, "seed": SEED_DEFAULT + 3, "kind": "normal"},
    # 契约测试 / 演示用小剖面。
    "quick": {"records": 4_000, "segments": 16, "seed": SEED_DEFAULT + 4, "kind": "normal"},
}

CALL_CONFIG = {
    "warmup_calls": 12,
    "tail_calls": 120,
    "naive_calls": 40,
    "bench_calls": 200,
    "scale_calls": 30,
    "external_naive_warmup": 5,
    "audit_calls": 30,
}

THRESHOLDS = {
    "rate_rel_tol": 1e-9,
    "internal_rate_rel_margin": 1e-12,
    "speedup_min": 2.5,
    "p95_median_max": 2.0,
    "max_median_max": 4.0,
    "rss_abs_mib": 256,
    "rss_kib_limit": 256 * 1024,
    "rss_growth_max_ratio": 1.5,
    "scale_throughput_retention_min": 0.60,
    "scale_record_factor": 3,
    "scale_segment_factor": 3,
    "mem4x_record_factor": 4,
    "ledger_default_max_entries": 2048,
    "ledger_retention_test_cap": 5,
    "ledger_retention_test_calls": 12,
    "chunk_split_count": 8,
}

SPAN_CHOICES = [3600, 7200, 21600, 43200, 86400, 172800, 604800, 1209600, 2592000]
CAMPAIGNS = ["C1", "C2", "C3", "C4", "C5", "C6"]
TEAMS = ["T-A", "T-B", "T-C", "T-D"]
NOTES = ["routine", "after-snow", "clear-sky", "cloudy", "survey", "check"]


def write_json(path: str, payload: Any) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def build_season_windows(segment_count: int) -> list[dict[str, Any]]:
    if SEASON_S % segment_count != 0:
        raise ValueError(f"season span {SEASON_S} 不能被区段数 {segment_count} 整除")
    width = SEASON_S // segment_count
    windows: list[dict[str, Any]] = []
    for index in range(segment_count):
        start = SEASON_START + index * width
        end = start + width
        windows.append({
            "index": index,
            "id": f"SEC-{index:03d}",
            "name": f"第{index + 1:02d}观测区段",
            "start": start,
            "end": end,
        })
    return windows


def make_record(rng: random.Random, seq: int, start: int, *, extreme_weights: bool,
                zero_freq_prob: float, mismatch_prob: float) -> dict[str, Any]:
    if rng.random() < zero_freq_prob:
        obs_freq = 0
    elif extreme_weights:
        obs_freq = max(1, int(10 ** rng.uniform(0.0, 6.0)))
    else:
        obs_freq = rng.randint(1, 240)
    mismatch = 1 if rng.random() < mismatch_prob else 0
    if extreme_weights:
        target_rate = 10 ** rng.uniform(math.log10(0.2), math.log10(60.0))
    else:
        target_rate = rng.uniform(0.2, 60.0)
    span_s = rng.choice(SPAN_CHOICES)
    displacement = round(target_rate * span_s / DAY_S, 6)
    record: dict[str, Any] = {
        "id": f"R-{seq:08d}",
        "start": start,
        "displacement_m": displacement,
        "span_s": span_s,
        "obs_freq": obs_freq,
        "mismatch": mismatch,
    }
    if rng.random() < 0.5:
        record["campaign"] = rng.choice(CAMPAIGNS)
    if rng.random() < 0.4:
        record["team"] = rng.choice(TEAMS)
    if rng.random() < 0.25:
        record["note"] = rng.choice(NOTES)
    return record


def build_edge_pack(rng: random.Random, bulk_count: int, group_a_segments: int = 128
                    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """返回 (windows, records, expectations)。group A 为随机主体窗口，group B 为 curated 窗口。"""
    windows = build_season_windows(group_a_segments)
    records: list[dict[str, Any]] = []
    seq = 1
    for _ in range(bulk_count):
        start = rng.randint(SEASON_START, SEASON_END - 1)
        records.append(make_record(rng, seq, start, extreme_weights=True,
                                   zero_freq_prob=0.01, mismatch_prob=0.12))
        seq += 1

    base_b = SEASON_END + 3 * DAY_S  # 与消融季留 3 天空隙
    day = DAY_S
    curated_windows = [
        ("EB-ZERO", "边界-全零权重区段", base_b, base_b + day),
        ("EB-SINGLE", "边界-单条有效区段", base_b + day, base_b + 2 * day),
        ("EB-LOW", "边界-覆盖不足两段", base_b + 2 * day, base_b + 4 * day),
        ("EB-OK", "边界-正常覆盖四段", base_b + 4 * day, base_b + 6 * day),
        ("EB-EXTREME", "边界-极端权重区段", base_b + 6 * day, base_b + 8 * day),
    ]
    for offset, (wid, name, start, end) in enumerate(curated_windows):
        windows.append({"index": group_a_segments + offset, "id": wid, "name": name,
                        "start": start, "end": end})

    expectations: list[dict[str, Any]] = []

    def add_curated(record: dict[str, Any], expected_section: str | None,
                    expected_weight: float) -> None:
        records.append(record)
        expectations.append({
            "id": record["id"],
            "expected_section_id": expected_section,
            "expected_weight": expected_weight,
        })

    def curated_record(rid: str, start: int, displacement: float, span_s: int,
                       obs_freq: int, mismatch: int) -> dict[str, Any]:
        return {"id": rid, "start": start, "displacement_m": displacement,
                "span_s": span_s, "obs_freq": obs_freq, "mismatch": mismatch,
                "campaign": "EDGE"}

    # --- EB-ZERO：三条记录权重全为 0（频次 0 / 失配门 / 两者） ---
    z0 = curated_record("EDGE-ZERO-F0", base_b + 3600, 12.0, day, 0, 0)
    add_curated(z0, "EB-ZERO", 0.0)
    z1 = curated_record("EDGE-ZERO-M1", base_b + 7200, 12.0, day, 12, 1)
    add_curated(z1, "EB-ZERO", 0.0)
    z2 = curated_record("EDGE-ZERO-BOTH", base_b + 10800, 12.0, day, 0, 1)
    add_curated(z2, "EB-ZERO", 0.0)

    # --- EB-SINGLE：仅一条正权有效记录，另一条零权 ---
    s_ok = curated_record("EDGE-SINGLE-OK", base_b + day + 3600, 10.0, day, 7, 0)
    add_curated(s_ok, "EB-SINGLE", 7.0)
    s_z = curated_record("EDGE-SINGLE-Z", base_b + day + 7200, 10.0, day, 0, 0)
    add_curated(s_z, "EB-SINGLE", 0.0)

    # --- EB-LOW：恰好两条有效（< min_effective_samples=3） ---
    add_curated(curated_record("EDGE-LOW-A", base_b + 2 * day + 3600, 4.0, day, 3, 0),
                "EB-LOW", 3.0)
    add_curated(curated_record("EDGE-LOW-B", base_b + 2 * day + day, 6.0, day, 5, 0),
                "EB-LOW", 5.0)
    add_curated(curated_record("EDGE-LOW-Z", base_b + 2 * day + 100_000, 6.0, day, 0, 0),
                "EB-LOW", 0.0)

    # --- EB-OK：四条有效，权重 2/4/8/16 ---
    for k, freq in enumerate([2, 4, 8, 16]):
        add_curated(curated_record(f"EDGE-OK-{k}", base_b + 4 * day + 3600 + k * 3600,
                                  3.0, day, freq, 0), "EB-OK", float(freq))

    # --- EB-EXTREME：同区段权重跨 6 个数量级（1 .. 1_000_000），速率取整数便于高精度复核 ---
    extreme_freqs = [1, 10, 100, 1_000, 10_000, 100_000, 1_000_000]
    extreme_rates = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0]
    fsum_weight = 0.0
    fsum_num = 0.0
    for k, (freq, rate) in enumerate(zip(extreme_freqs, extreme_rates)):
        rid = f"EDGE-EXTREME-{k}"
        start = base_b + 6 * day + 3600 + k * 1800
        add_curated(curated_record(rid, start, rate, day, freq, 0),
                    "EB-EXTREME", float(freq))
        fsum_weight = math.fsum([fsum_weight, float(freq)])
        fsum_num = math.fsum([fsum_num, float(freq) * rate])
    add_curated(curated_record("EDGE-EXTREME-Z0", base_b + 6 * day + 20_000, 9.0, day, 0, 0),
                "EB-EXTREME", 0.0)
    add_curated(curated_record("EDGE-EXTREME-M1", base_b + 6 * day + 30_000, 9.0, day, 50, 1),
                "EB-EXTREME", 0.0)

    section_expectations = [
        # 每个 curated 区段除自身标记样本外，还落入 3 条零权边界探针
        # （左边界 AT、左边界+1s AFTER、右边界-1s BEFORE），故 assigned 各 +3。
        {"section_id": "EB-ZERO", "expected_assigned": 6, "expected_effective": 0,
         "expected_flags": ["all_zero_weight", "insufficient_coverage"],
         "expected_status": "all_zero_weight", "expected_rate": None},
        {"section_id": "EB-SINGLE", "expected_assigned": 5, "expected_effective": 1,
         "expected_flags": ["single_effective", "insufficient_coverage"],
         "expected_status": "single_effective",
         "expected_rate": 10.0},
        {"section_id": "EB-LOW", "expected_assigned": 6, "expected_effective": 2,
         "expected_flags": ["insufficient_coverage"],
         "expected_status": "insufficient_coverage",
         "expected_rate": (3 * 4.0 + 5 * 6.0) / (3 + 5)},
        {"section_id": "EB-OK", "expected_assigned": 7, "expected_effective": 4,
         "expected_flags": [], "expected_status": "published",
         "expected_rate": (2 * 3.0 + 4 * 3.0 + 8 * 3.0 + 16 * 3.0) / (2 + 4 + 8 + 16)},
        {"section_id": "EB-EXTREME", "expected_assigned": 12, "expected_effective": 7,
         "expected_flags": [], "expected_status": "published",
         "expected_rate": fsum_num / fsum_weight},
    ]
    expectations_payload = {
        "schema": "glacier-edge-expectations-v1",
        "boundary_rule": "half_open_[start,end)",
        "section_expectations": section_expectations,
        "records": expectations,
    }

    # --- 边界逐条探针：落在每个窗口边及其 ±1 秒 ---
    edges = [window[2] for window in curated_windows] + [curated_windows[-1][3]]
    for edge_index, edge_time in enumerate(edges):
        # 恰好落在边界：左边界规则 -> 以该时刻为 start 的窗口；最终右端 -> None
        expected_at_edge = next((window[0] for window in curated_windows if window[2] == edge_time), None)
        add_curated(curated_record(f"EDGE-BOUND-E{edge_index}-AT", edge_time, 1.0, day, 0, 0),
                    expected_at_edge, 0.0)
        # 边界前一秒 -> 以该边为 end 的窗口；第一条边之前是空隙 -> None
        before = edge_time - 1
        expected_before = next((window[0] for window in curated_windows if window[3] == edge_time), None)
        add_curated(curated_record(f"EDGE-BOUND-E{edge_index}-BEFORE", before, 1.0, day, 0, 0),
                    expected_before, 0.0)
        # 边界后一秒 -> 以该边为 start 的窗口（最后一条边之后无窗口 -> None）
        after = edge_time + 1
        expected_after = next((window[0] for window in curated_windows if window[2] == edge_time), None)
        add_curated(curated_record(f"EDGE-BOUND-E{edge_index}-AFTER", after, 1.0, day, 0, 0),
                    expected_after, 0.0)

    return windows, records, expectations_payload


WEIGHT_RULES = {
    "schema": "glacier-weight-rules-v1",
    "rule_id": "field-freq-mismatch-v1",
    "matched_factor": 1.0,
    "mismatch_factor": 0.0,
    "min_effective_samples": 3,
    "effective_weight_condition": "w > 0",
    "formula": "w = obs_freq * (mismatch == 0 ? matched_factor : mismatch_factor)",
    "record_rate_formula": "r_m_per_day = displacement_m * 86400.0 / span_s",
}

WEIGHT_RULES_TXT = """冰川监测站 权重规则说明（field-freq-mismatch-v1）
==========================================

1. 每条变长位移观测记录给出：野外观测频次 obs_freq（非负整数，贡献该记录的野外
   观测次数）与失配标志 mismatch（0=匹配，1=失配）。
2. 记录权重按频次与失配标志组合计算：
       w = obs_freq * q
   其中 mismatch == 0 时 q = matched_factor（本季口径为 1.0）；
        mismatch == 1 时 q = mismatch_factor（本季口径为 0.0，失配记录权重计零，
   不进入有效样本）。
3. obs_freq == 0 的记录同样权重为 0。仅 w > 0 且起始时刻落入某区段半开窗口
   [start, end) 的记录计为该区段有效样本。
4. 记录级位移速率（米/天）：r = displacement_m * 86400 / span_s。
5. 区段加权位移速率：R = sum(w_i * r_i) / sum(w_i)，按记录文件顺序做充分统计量
   归约；有效样本计数为区段内 w > 0 的记录数。
6. 覆盖裁决阈值 min_effective_samples = 3：有效计数为 0 标记 all_zero_weight；
   为 1 标记 single_effective；小于 3 标记 insufficient_coverage；否则 status=published。

本说明与 weight_rules.json 的参数逐字段一致，内核从该 JSON 读取口径参数。
"""


def generate_package(root: str, profile: str, seed: int | None = None,
                      records: int | None = None, segments: int | None = None) -> dict[str, Any]:
    if profile not in PROFILES:
        raise SystemExit(f"unknown profile {profile!r}; choose from {sorted(PROFILES)}")
    spec = PROFILES[profile]
    chosen_seed = seed if seed is not None else spec["seed"]
    record_count = records if records is not None else spec["records"]
    segment_count = segments if segments is not None else spec["segments"]
    os.makedirs(root, exist_ok=True)
    rng = random.Random(chosen_seed)

    expectations_payload: dict[str, Any] | None = None
    if spec["kind"] == "edge":
        windows, record_list, expectations_payload = build_edge_pack(
            rng, record_count, segment_count)
        total_records = len(record_list)
    else:
        windows = build_season_windows(segment_count)
        record_list = []
        for seq in range(1, record_count + 1):
            start = rng.randint(SEASON_START, SEASON_END - 1)
            record_list.append(make_record(
                rng, seq, start, extreme_weights=False,
                zero_freq_prob=0.03, mismatch_prob=0.08))
        total_records = len(record_list)

    windows_payload = {
        "schema": "glacier-windows-v1",
        "time_unit": "epoch_seconds",
        "boundary_rule": "half_open_[start,end)",
        "season_start": SEASON_START,
        "season_end": SEASON_END,
        "segments": windows,
    }
    write_json(os.path.join(root, "windows.json"), windows_payload)
    write_json(os.path.join(root, "weight_rules.json"), WEIGHT_RULES)
    with open(os.path.join(root, "weight_rules.txt"), "w", encoding="utf-8", newline="\n") as handle:
        handle.write(WEIGHT_RULES_TXT)
    if expectations_payload is not None:
        write_json(os.path.join(root, "edge_expectations.json"), expectations_payload)

    records_path = os.path.join(root, "records.jsonl")
    with open(records_path, "w", encoding="utf-8", newline="\n") as handle:
        for record in record_list:
            handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")))
            handle.write("\n")

    batch_id = f"glacier-{profile}-{chosen_seed:x}"
    config = {
        "schema": "glacier-batch-config-v1",
        "generator": GENERATOR_VERSION,
        "batch_id": batch_id,
        "profile": profile,
        "seed": chosen_seed,
        "record_count": total_records,
        "segment_count": len(windows),
        "files": {
            "records": "records.jsonl",
            "windows": "windows.json",
            "weight_rules": "weight_rules.json",
            "rules_text": "weight_rules.txt",
            "edge_expectations": "edge_expectations.json" if expectations_payload else None,
        },
        "call_config": CALL_CONFIG,
        "thresholds": THRESHOLDS,
    }
    write_json(os.path.join(root, "config.json"), config)
    return config


def main() -> int:
    parser = argparse.ArgumentParser(description="生成冰川监测站批次包（固定种子、可重复）")
    parser.add_argument("--root", required=True, help="数据包输出目录")
    parser.add_argument("--profile", choices=sorted(PROFILES), default="base")
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--records", type=int, default=None, help="覆盖剖面记录数")
    parser.add_argument("--segments", type=int, default=None, help="覆盖普通剖面区段数")
    args = parser.parse_args()
    config = generate_package(args.root, args.profile, args.seed, args.records, args.segments)
    print(json.dumps({"ok": True, "root": os.path.abspath(args.root),
                      "profile": args.profile, "batch_id": config["batch_id"],
                      "record_count": config["record_count"],
                      "segment_count": config["segment_count"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
