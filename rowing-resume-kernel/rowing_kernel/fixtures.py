"""固定种子生成全套本地可重复数据。

运行：``python -m rowing_kernel.fixtures``

生成内容：
- data/config/sampling_config.json        采样配置（B=4, G=4, R=2, seed 固定）
- data/stream/rowing_samples.jsonl        赛艇终端样本流（192 原始 + 5 晚到补传）
- data/index/shard_index_pre.json         抢占前分片索引（训练/基线使用）
- data/index/shard_index_post.json        抢占后追加补传键的分片索引
- data/events/preemption_events.json      落在梯度累积中间步的抢占事件
- data/ledger/ledger_*.jsonl              抢占前/安全续训/粗粒度重启/基线/回填账本
- data/ledger/ledger_manifest.json        账本角色与比对期望

所有时间戳与随机噪声均由固定种子/固定规格派生，重复运行字节级稳定。
"""

from __future__ import annotations

import hashlib
import math
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .jsonio import dump_json, write_jsonl
from .planner import SamplingConfig, build_plan

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"

SEED = 20261202
MICRO_BATCH_SIZE = 4
GRAD_ACCUM_STEPS = 4
WORLD_SIZE = 2
RANK_SHARDS = {"0": ["shard-00", "shard-02"], "1": ["shard-01", "shard-03"]}

CST = timezone(timedelta(hours=8))

RUN_A_START = datetime(2026, 12, 2, 9, 40, 0, tzinfo=CST)
EVENT_TIME = datetime(2026, 12, 2, 10, 15, 42, tzinfo=CST)
RUN_B_START = datetime(2026, 12, 2, 10, 22, 0, tzinfo=CST)
BASELINE_START = datetime(2026, 11, 21, 9, 0, 0, tzinfo=CST)
BACKFILL_START = datetime(2026, 12, 2, 10, 50, 0, tzinfo=CST)
MB_SECONDS = 160

# 每个分片：终端/艇/会话、样本数、起始采集时间、基础桨频、噪声种子、异常爆发区间（0-based 下标）
SHARD_SPECS: list[dict[str, Any]] = [
    {
        "shard_id": "shard-00", "num": "S00", "terminal": "TERM-ROW-01",
        "boat": "BOAT-01", "session": "SESS-20261120-AM", "tag": "B01-AM",
        "count": 48, "start": "2026-11-20T06:30:00+08:00", "step_sec": 15,
        "base_spm": 27.6, "noise_seed": 101,
        "bursts": {20: 42.5, 21: 45.1, 22: 43.0},
    },
    {
        "shard_id": "shard-01", "num": "S01", "terminal": "TERM-ROW-02",
        "boat": "BOAT-02", "session": "SESS-20261120-AM", "tag": "B02-AM",
        "count": 48, "start": "2026-11-20T06:30:00+08:00", "step_sec": 15,
        "base_spm": 26.2, "noise_seed": 202,
        "bursts": {30: 40.2, 31: 41.6},
    },
    {
        "shard_id": "shard-02", "num": "S02", "terminal": "TERM-ROW-03",
        "boat": "BOAT-03", "session": "SESS-20261120-AM", "tag": "B03-AM",
        "count": 48, "start": "2026-11-20T06:31:00+08:00", "step_sec": 15,
        "base_spm": 28.1, "noise_seed": 303,
        "bursts": {18: 41.8, 19: 44.0, 20: 42.6},
    },
    {
        "shard_id": "shard-03", "num": "S03", "terminal": "TERM-ROW-04",
        "boat": "BOAT-04", "session": "SESS-20261120-AM", "tag": "B04-AM",
        "count": 48, "start": "2026-11-20T06:30:00+08:00", "step_sec": 15,
        "base_spm": 25.8, "noise_seed": 404,
        "bursts": {20: 40.5, 21: 43.2, 22: 41.0},
    },
]

# 抢占后才补传到索引的早采集片段（键顺序即追加顺序）
LATE_SPECS: list[dict[str, Any]] = [
    {
        "shard_id": "shard-00", "num": "S00", "boat": "BOAT-01", "tag": "B01-AM",
        "fragment_id": "FRAG-LATE-S00-20261202",
        "arrived_at": "2026-12-02T10:18:00+08:00",
        "noise_seed": 505,
        "start": "2026-11-20T06:21:00+08:00", "step_sec": 12,
        "rates": [27.6, 29.4, 45.2, 30.1, 28.8],
        "rolls": [1.1, -0.6, 8.6, 0.8, -1.0],
    },
    {
        "shard_id": "shard-01", "num": "S01", "boat": "BOAT-02", "tag": "B02-AM",
        "fragment_id": "FRAG-LATE-S01-20261202",
        "arrived_at": "2026-12-02T10:19:10+08:00",
        "noise_seed": 606,
        "start": "2026-11-20T06:19:10+08:00", "step_sec": 15,
        "rates": [30.4, 42.6, 40.1, 28.9],
        "rolls": [1.4, 7.5, 7.1, -0.9],
    },
]


def iso(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


def make_key(tag: str, shard_num: str, label: str) -> str:
    return f"ROW-{tag}-{shard_num}-{label}"


def checksum_keys(keys: list[str]) -> str:
    return hashlib.sha256("\n".join(keys).encode("utf-8")).hexdigest()[:32]


def build_config() -> dict[str, Any]:
    return {
        "schema": "rowing-kernel/sampling-config/v1",
        "task": "rowing_stroke_rate_anomaly",
        "generated_by": "rowing_kernel.fixtures",
        "seed": SEED,
        "shuffle": True,
        "micro_batch_size": MICRO_BATCH_SIZE,
        "grad_accum_steps": GRAD_ACCUM_STEPS,
        "world_size": WORLD_SIZE,
        "rank_shards": RANK_SHARDS,
        "sampling_semantics": {
            "global_step_samples_per_rank": MICRO_BATCH_SIZE * GRAD_ACCUM_STEPS,
            "global_step_total_samples": MICRO_BATCH_SIZE * GRAD_ACCUM_STEPS * WORLD_SIZE,
            "ordering": "rank 按 rank_shards 顺序拼接分片规范键；每全局步占用连续 B*G 步块，"
                        "步块内用 seed+rank 派生 Random 做 Fisher-Yates 打乱，微批为排列上连续 B 键",
        },
        "anomaly": {
            "window_seconds": 60,
            "min_samples": 4,
            "stroke_rate_low": 18.0,
            "stroke_rate_high": 36.0,
            "z_threshold": 2.5,
            "note": "桨频单位 spm（桨/分钟）；窗口按 collected_at 对齐分桶",
        },
    }


def generate_original_samples() -> tuple[list[dict[str, Any]], dict[str, list[str]], dict[str, dict[str, Any]]]:
    samples: list[dict[str, Any]] = []
    keys_by_shard: dict[str, list[str]] = {}
    index_meta: dict[str, dict[str, Any]] = {}
    for spec in SHARD_SPECS:
        rng = random.Random(spec["noise_seed"])
        start = datetime.fromisoformat(spec["start"])
        keys: list[str] = []
        last_time = start
        for idx in range(spec["count"]):
            moment = start + timedelta(seconds=idx * spec["step_sec"])
            last_time = moment
            if idx in spec["bursts"]:
                spm = round(spec["bursts"][idx] + rng.uniform(-0.4, 0.4), 2)
                roll = round(rng.uniform(6.0, 9.5), 2)
                quality = "anomaly_suspect"
            else:
                spm = round(
                    spec["base_spm"]
                    + 1.1 * math.sin(idx / 3.0)
                    + rng.uniform(-0.8, 0.8),
                    2,
                )
                roll = round(rng.uniform(-1.6, 1.6), 2)
                quality = "ok"
            pitch = round(2.6 + rng.uniform(-1.3, 1.3), 2)
            heave = round(rng.uniform(-0.12, 0.12), 3)
            split = round(120.0 - (spm - 26.0) * 0.9 + rng.uniform(-0.6, 0.6), 2)
            key = make_key(spec["tag"], spec["num"], f"{idx + 1:04d}")
            keys.append(key)
            ingested = moment + timedelta(seconds=6 + rng.randint(0, 5))
            samples.append(
                {
                    "key": key,
                    "shard_id": spec["shard_id"],
                    "terminal_id": spec["terminal"],
                    "boat_id": spec["boat"],
                    "session_id": spec["session"],
                    "seq": idx + 1,
                    "collected_at": iso(moment),
                    "ingested_at": iso(ingested),
                    "quality": quality,
                    "channels": {
                        "stroke_rate_spm": spm,
                        "split_500m_sec": split,
                        "pitch_deg": pitch,
                        "roll_deg": roll,
                        "heave_m": heave,
                    },
                }
            )
        keys_by_shard[spec["shard_id"]] = keys
        index_meta[spec["shard_id"]] = {
            "terminal_id": spec["terminal"],
            "boat_id": spec["boat"],
            "session_id": spec["session"],
            "first_collected_at": iso(start),
            "last_collected_at": iso(last_time),
        }
    return samples, keys_by_shard, index_meta


def generate_late_samples() -> tuple[list[dict[str, Any]], dict[str, list[str]], dict[str, list[dict[str, Any]]]]:
    samples: list[dict[str, Any]] = []
    late_keys_by_shard: dict[str, list[str]] = {}
    fragment_meta: dict[str, list[dict[str, Any]]] = {}
    terminal_by_shard = {spec["shard_id"]: spec["terminal"] for spec in SHARD_SPECS}
    for spec in LATE_SPECS:
        start = datetime.fromisoformat(spec["start"])
        arrived = datetime.fromisoformat(spec["arrived_at"])
        keys: list[str] = []
        fragments: list[dict[str, Any]] = []
        for idx, (rate, roll) in enumerate(zip(spec["rates"], spec["rolls"])):
            moment = start + timedelta(seconds=idx * spec["step_sec"])
            label = f"L{idx + 1:02d}"
            key = make_key(spec["tag"], spec["num"], label)
            keys.append(key)
            rng = random.Random(spec["noise_seed"] + idx)
            samples.append(
                {
                    "key": key,
                    "shard_id": spec["shard_id"],
                    "terminal_id": terminal_by_shard[spec["shard_id"]],
                    "boat_id": spec["boat"],
                    "session_id": "SESS-20261120-AM",
                    "seq": 1000 + idx + 1,
                    "collected_at": iso(moment),
                    "ingested_at": iso(arrived + timedelta(seconds=idx * 3)),
                    "quality": "late_retransmission",
                    "retransmission": True,
                    "fragment_id": spec["fragment_id"],
                    "channels": {
                        "stroke_rate_spm": round(float(rate) + rng.uniform(-0.2, 0.2), 2),
                        "split_500m_sec": round(120.0 - (rate - 26.0) * 0.9 + rng.uniform(-0.4, 0.4), 2),
                        "pitch_deg": round(2.4 + rng.uniform(-1.0, 1.0), 2),
                        "roll_deg": round(float(roll), 2),
                        "heave_m": round(rng.uniform(-0.1, 0.1), 3),
                    },
                }
            )
            fragments.append({"key": key, "collected_at": iso(moment)})
        late_keys_by_shard[spec["shard_id"]] = keys
        fragment_meta[spec["shard_id"]] = [
            {"fragment_id": spec["fragment_id"], "arrived_at": spec["arrived_at"], "keys": keys}
        ]
    return samples, late_keys_by_shard, fragment_meta


def build_index_document(
    *,
    version: str,
    keys_by_shard: dict[str, list[str]],
    meta: dict[str, dict[str, Any]],
    late_keys_by_shard: dict[str, list[str]] | None = None,
    fragment_meta: dict[str, list[dict[str, Any]]] | None = None,
    updated_at: str | None = None,
) -> dict[str, Any]:
    shards = []
    for spec in SHARD_SPECS:
        shard_id = spec["shard_id"]
        keys = list(keys_by_shard[shard_id])
        entry: dict[str, Any] = {
            "shard_id": shard_id,
            "terminal_id": meta[shard_id]["terminal_id"],
            "boat_id": meta[shard_id]["boat_id"],
            "session_id": meta[shard_id]["session_id"],
            "path": f"stream/rowing_samples.jsonl#{shard_id}",
            "key_count": len(keys),
            "keys": keys,
            "first_collected_at": meta[shard_id]["first_collected_at"],
            "last_collected_at": meta[shard_id]["last_collected_at"],
            "checksum_sha256": checksum_keys(keys),
        }
        if late_keys_by_shard and shard_id in late_keys_by_shard:
            late_keys = late_keys_by_shard[shard_id]
            entry["keys"] = keys + late_keys
            entry["key_count"] = len(entry["keys"])
            entry["checksum_sha256"] = checksum_keys(entry["keys"])
            entry["late_keys"] = late_keys
            entry["appended_fragments"] = (fragment_meta or {}).get(shard_id, [])
            entry["index_updated_at"] = updated_at
        shards.append(entry)
    return {
        "schema": "rowing-kernel/shard-index/v1",
        "index_version": version,
        "generated_by": "rowing_kernel.fixtures",
        "seed": SEED,
        "shard_count": len(shards),
        "shards": shards,
    }


def build_event_document() -> dict[str, Any]:
    return {
        "schema": "rowing-kernel/preemption-events/v1",
        "events": [
            {
                "event_id": "PREEMPT-ROW-20261202-001",
                "type": "task_preempted",
                "cluster": "preemptible-gpu-pool-a",
                "run_id": "run-rowing-20261202-a-preempted",
                "occurred_at": iso(EVENT_TIME),
                "reason": "spot_instance_reclaimed",
                "detail": "抢占式实例被回收；事件时刻位于全局步 3 的梯度累积窗口，微批索引 2 执行中",
                "checkpoint": {
                    "checkpoint_id": "ckpt-rowing-step003",
                    "committed_optimizer_steps": 3,
                    "global_step": 3,
                    "saved_at": "2026-12-02T10:09:35+08:00",
                    "artifact": "checkpoints/ckpt-rowing-step003",
                },
                "training_state": {
                    "global_step": 3,
                    "grad_accum_steps": GRAD_ACCUM_STEPS,
                    "micro_batch_size": MICRO_BATCH_SIZE,
                    "world_size": WORLD_SIZE,
                    "seed": SEED,
                    "shuffle": True,
                    "completed_microbatches_in_step": 2,
                    "completed_microbatches_per_rank_total": 14,
                    "rng_consumed_global_steps": 3,
                    "ledger_high_watermark_ordinal": 13,
                },
            }
        ],
    }


def _record_from_site(site: Any, run_id: str, segment: str, moment: datetime) -> dict[str, Any]:
    return {
        "key": site.key,
        "run_id": run_id,
        "segment": segment,
        "rank": site.rank,
        "shard_id": site.shard_id,
        "global_step": site.global_step,
        "mb_index": site.mb_index,
        "mb_ordinal": site.mb_ordinal,
        "consumption_position": site.consumption_position,
        "perm_position": site.perm_position,
        "shard_offset": site.shard_offset,
        "recorded_at": iso(moment + timedelta(seconds=site.consumption_position * 2)),
    }


def generate_ledger_files(plan) -> dict[str, Path]:
    ledger_dir = DATA_DIR / "ledger"
    ledger_dir.mkdir(parents=True, exist_ok=True)
    paths: dict[str, Path] = {}

    def write_mb_ledger(
        filename: str,
        run_id: str,
        segment: str,
        ordinals: list[int],
        base_time: datetime,
        *,
        ordinal_time_offset: bool,
    ) -> Path:
        records: list[dict[str, Any]] = []
        for rank in sorted(plan.ranks):
            for ordinal in ordinals:
                mb = plan.ranks[rank].microbatch(ordinal)
                if ordinal_time_offset:
                    moment = base_time + timedelta(seconds=ordinal * MB_SECONDS)
                else:
                    moment = base_time + timedelta(seconds=(ordinal - ordinals[0]) * MB_SECONDS)
                for site in mb.key_sites:
                    records.append(_record_from_site(site, run_id, segment, moment))
        path = ledger_dir / filename
        write_jsonl(path, records)
        paths[filename] = path
        return path

    write_mb_ledger(
        "ledger_preempted.jsonl",
        "run-rowing-20261202-a-preempted",
        "preempted",
        list(range(0, 14)),
        RUN_A_START,
        ordinal_time_offset=True,
    )
    write_mb_ledger(
        "ledger_resume_safe.jsonl",
        "run-rowing-20261202-b-resume-safe",
        "resume_safe",
        list(range(14, 24)),
        RUN_B_START,
        ordinal_time_offset=False,
    )
    write_mb_ledger(
        "ledger_resume_naive.jsonl",
        "run-rowing-20261202-b-resume-naive",
        "coarse_checkpoint_restart",
        list(range(12, 24)),
        RUN_B_START,
        ordinal_time_offset=False,
    )
    write_mb_ledger(
        "ledger_baseline.jsonl",
        "run-rowing-20261121-ref-uninterrupted",
        "uninterrupted_baseline",
        list(range(0, 24)),
        BASELINE_START,
        ordinal_time_offset=True,
    )

    # 回填账本：晚到补传键按分片组成回填微批（允许尾批不足 B）
    backfill_records: list[dict[str, Any]] = []
    post_index = load_post_index()
    rank_of_shard = {sid: int(rank) for rank, sids in RANK_SHARDS.items() for sid in sids}
    clock = BACKFILL_START
    for shard in post_index["shards"]:
        late_keys = shard.get("late_keys", [])
        if not late_keys:
            continue
        for position, key in enumerate(late_keys):
            shard_offset = shard["keys"].index(key)
            group = position // MICRO_BATCH_SIZE
            backfill_records.append(
                {
                    "key": key,
                    "run_id": "run-rowing-20261202-c-backfill",
                    "segment": "late_backfill",
                    "rank": rank_of_shard[shard["shard_id"]],
                    "shard_id": shard["shard_id"],
                    "global_step": 6,
                    "mb_index": group,
                    "mb_ordinal": None,
                    "consumption_position": position % MICRO_BATCH_SIZE,
                    "perm_position": None,
                    "shard_offset": shard_offset,
                    "recorded_at": iso(clock + timedelta(seconds=position * 20)),
                }
            )
    paths["ledger_backfill.jsonl"] = write_jsonl(ledger_dir / "ledger_backfill.jsonl", backfill_records)

    naive_first = plan.ranks[0].microbatch(12).key_sites[0]
    manifest = {
        "schema": "rowing-kernel/ledger-manifest/v1",
        "ledgers": {
            "preempted": {"file": "ledger_preempted.jsonl", "role": "before_restart",
                          "run_id": "run-rowing-20261202-a-preempted"},
            "resume_safe": {"file": "ledger_resume_safe.jsonl", "role": "after_restart_safe",
                            "run_id": "run-rowing-20261202-b-resume-safe"},
            "resume_naive": {"file": "ledger_resume_naive.jsonl", "role": "coarse_checkpoint_restart",
                             "run_id": "run-rowing-20261202-b-resume-naive"},
            "baseline": {"file": "ledger_baseline.jsonl", "role": "uninterrupted_reference",
                         "run_id": "run-rowing-20261121-ref-uninterrupted"},
            "backfill": {"file": "ledger_backfill.jsonl", "role": "late_fragment_backfill",
                         "run_id": "run-rowing-20261202-c-backfill"},
        },
        "comparisons": [
            {
                "name": "safe_resume_exactly_once",
                "before": "preempted", "after": "resume_safe",
                "universe": "canonical_plan",
                "expect": {"kind": "disjoint_cover"},
            },
            {
                "name": "naive_coarse_restart_overlap",
                "before": "preempted", "after": "resume_naive",
                "universe": "canonical_plan",
                "expect": {
                    "kind": "has_overlap",
                    "first_overlap_at": {
                        "rank": naive_first.rank,
                        "global_step": naive_first.global_step,
                        "mb_index": naive_first.mb_index,
                        "shard_id": naive_first.shard_id,
                    },
                },
            },
            {
                "name": "late_backfill_disjoint",
                "before": "preempted", "after": "backfill",
                "universe": "late_arrivals",
                "expect": {"kind": "disjoint_new_keys"},
            },
        ],
    }
    dump_json(ledger_dir / "ledger_manifest.json", manifest)
    return paths


def load_post_index() -> dict[str, Any]:
    import json

    return json.loads((DATA_DIR / "index" / "shard_index_post.json").read_text(encoding="utf-8"))


def main() -> int:
    (DATA_DIR / "config").mkdir(parents=True, exist_ok=True)
    (DATA_DIR / "index").mkdir(parents=True, exist_ok=True)
    (DATA_DIR / "stream").mkdir(parents=True, exist_ok=True)
    (DATA_DIR / "events").mkdir(parents=True, exist_ok=True)

    config = build_config()
    dump_json(DATA_DIR / "config" / "sampling_config.json", config)

    original_samples, keys_by_shard, index_meta = generate_original_samples()
    late_samples, late_keys, fragment_meta = generate_late_samples()
    all_samples = original_samples + late_samples
    write_jsonl(DATA_DIR / "stream" / "rowing_samples.jsonl", all_samples)

    pre_index = build_index_document(
        version="preempt-20261202T101542",
        keys_by_shard=keys_by_shard,
        meta=index_meta,
    )
    dump_json(DATA_DIR / "index" / "shard_index_pre.json", pre_index)

    post_index = build_index_document(
        version="post-late-arrival-20261202T102000",
        keys_by_shard=keys_by_shard,
        meta=index_meta,
        late_keys_by_shard=late_keys,
        fragment_meta=fragment_meta,
        updated_at="2026-12-02T10:20:00+08:00",
    )
    dump_json(DATA_DIR / "index" / "shard_index_post.json", post_index)

    dump_json(DATA_DIR / "events" / "preemption_events.json", build_event_document())

    cfg = SamplingConfig.from_dict(config)
    plan = build_plan(cfg, pre_index, index_source="data/index/shard_index_pre.json")
    ledger_paths = generate_ledger_files(plan)

    print("fixtures 生成完成：")
    print(f"  样本记录: {len(all_samples)}（原始 {len(original_samples)} + 晚到 {len(late_samples)}）")
    print(f"  分片: {len(pre_index['shards'])}；计划全局步/rank: {plan.global_step_count}，"
          f"微批/rank: {plan.total_microbatches_per_rank}，键总数: {len(plan.all_key_sites())}")
    print(f"  账本文件: {len(ledger_paths)} 个 JSONL + ledger_manifest.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
