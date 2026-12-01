#!/usr/bin/env python3
"""独立验收计算器（不导入 rowing_kernel 包，仅用标准库）。

验收路径：
1. 从 data/ 原始文件按 README 记载的采样规格独立展开位点，逐样本比对
   out/sites.json（内核 sites 动作产物）的键序列与坐标；
2. 用样本键集合差集核对安全续训账本：与抢占前账本无交集、并集恰为
   全量计划键（无重复、无遗漏），并逐 rank 比对消费顺序；
3. 对粗粒度重启（naive）账本独立定位首个重叠分歧，核对坐标；
4. 内存中构造截断账本，验证首个缺失位点定位；
5. 续训段 vs 未中断基线对应段逐键比对；
6. 晚到补传键、回填账本与恢复报告字段一致性。

运行：``python3 tools/acceptance_check.py``（先执行 run_demo.sh 或四个 CLI 动作）。
"""

from __future__ import annotations

import hashlib
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
OUT = ROOT / "out"
RANK_SEED_STRIDE = 1_000_003

failures: list[str] = []
checks_run = 0


def check(name: str, condition: bool, detail: str = "") -> None:
    global checks_run
    checks_run += 1
    mark = "PASS" if condition else "FAIL"
    print(f"  [{mark}] {name}" + (f" — {detail}" if detail else ""))
    if not condition:
        failures.append(f"{name}: {detail}")


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def load_jsonl(path: Path) -> list[dict]:
    records = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            records.append(json.loads(line))
    return records


def fy_permutation(rng: random.Random, size: int) -> list[int]:
    perm = list(range(size))
    for i in range(size - 1, 0, -1):
        j = rng.randrange(i + 1)
        perm[i], perm[j] = perm[j], perm[i]
    return perm


def independent_expand(config: dict, index: dict) -> dict:
    """独立展开：返回 rank -> 按消费顺序的位点行与微批结构。"""

    b = int(config["micro_batch_size"])
    g = int(config["grad_accum_steps"])
    r_count = int(config["world_size"])
    seed = int(config["seed"])
    shuffle = bool(config.get("shuffle", True))
    rank_shards = {int(k): v for k, v in config["rank_shards"].items()}
    shard_keys = {s["shard_id"]: list(s["keys"]) for s in index["shards"]}

    result: dict[int, dict] = {}
    all_rows: list[list] = []
    for rank in range(r_count):
        shard_ids = list(rank_shards[rank])
        spans = []
        pool: list[str] = []
        for sid in shard_ids:
            keys = shard_keys[sid]
            spans.append((sid, len(pool), len(pool) + len(keys)))
            pool.extend(keys)
        block_size = b * g
        assert len(pool) % block_size == 0
        step_count = len(pool) // block_size
        rng = random.Random(seed + rank * RANK_SEED_STRIDE) if shuffle else None
        steps = []
        for step in range(step_count):
            block_start = step * block_size
            perm = fy_permutation(rng, block_size) if rng is not None else list(range(block_size))
            mbs = []
            for k in range(g):
                p0, p1 = k * b, (k + 1) * b
                keys = []
                sites = []
                for pos in range(p0, p1):
                    q = perm[pos]
                    stream_offset = block_start + q
                    sid = next(
                        sid for sid, start, end in spans if start <= stream_offset < end
                    )
                    span_start = next(
                        start for span_sid, start, end in spans if span_sid == sid
                    )
                    shard_offset = stream_offset - span_start
                    key = pool[stream_offset]
                    keys.append(key)
                    site = {
                        "key": key,
                        "rank": rank,
                        "global_step": step,
                        "mb_index": k,
                        "mb_ordinal": step * g + k,
                        "consumption_position": pos - p0,
                        "perm_position": pos,
                        "stream_offset": stream_offset,
                        "shard_id": sid,
                        "shard_offset": shard_offset,
                    }
                    sites.append(site)
                    all_rows.append([rank, step, step * g + k, pos - p0, key])
                mbs.append({"mb_index": k, "mb_ordinal": step * g + k, "keys": keys, "sites": sites})
            steps.append({"global_step": step, "permutation": perm, "microbatches": mbs})
        result[rank] = {"shard_ids": shard_ids, "pool": pool, "steps": steps, "spans": spans}
    digest = hashlib.sha256(
        json.dumps(all_rows, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return {"ranks": result, "sequence_hash": digest, "all_rows": all_rows}


def main() -> int:
    print("== 独立验收计算器（tools/acceptance_check.py） ==")
    config = load_json(DATA / "config" / "sampling_config.json")
    pre_index = load_json(DATA / "index" / "shard_index_pre.json")
    post_index = load_json(DATA / "index" / "shard_index_post.json")

    required_artifacts = [
        OUT / "sites.json",
        OUT / "ledger_diff.json",
        OUT / "resume_compare.json",
        OUT / "recovery_report.json",
    ]
    missing = [str(path.relative_to(ROOT)) for path in required_artifacts if not path.exists()]
    if missing:
        print("缺少内核产物，请先在项目目录运行 `./run_demo.sh` 或依次执行四个 CLI 动作：")
        for item in missing:
            print(f"  - {item}")
        return 2

    print("\n[1] 独立位点展开 vs out/sites.json 逐样本比对")
    expected = independent_expand(config, pre_index)
    sites_path = OUT / "sites.json"
    check("out/sites.json 已由 sites 动作生成", sites_path.exists(), str(sites_path))
    if not sites_path.exists():
        print("请先运行: python3 -m rowing_kernel.cli sites")
        return 2
    sites_doc = load_json(sites_path)
    check(
        "sites.json 重复解析确定性标记为 True",
        sites_doc.get("determinism", {}).get("stable_across_repeated_parsing") is True,
    )
    check("sites.json 序列指纹与独立计算器一致",
          sites_doc["sequence_fingerprint"] == expected["sequence_hash"],
          f"kernel={sites_doc['sequence_fingerprint'][:16]} independent={expected['sequence_hash'][:16]}")

    sample_compared = 0
    coord_mismatch = 0
    for rank_doc in sites_doc["ranks"]:
        rank = int(rank_doc["rank"])
        exp_rank = expected["ranks"][rank]
        check(f"rank {rank} 分片归属一致", rank_doc["shard_assignment"] == exp_rank["shard_ids"])
        for step_doc, exp_step in zip(rank_doc["steps"], exp_rank["steps"]):
            if step_doc["global_step"] != exp_step["global_step"]:
                coord_mismatch += 1
                continue
            if step_doc["permutation"] != exp_step["permutation"]:
                coord_mismatch += 1
            for mb_doc, exp_mb in zip(step_doc["microbatches"], exp_step["microbatches"]):
                sample_compared += len(exp_mb["keys"])
                if mb_doc["keys"] != exp_mb["keys"]:
                    coord_mismatch += 1
                    print(f"    键序列分歧 rank={rank} ordinal={exp_mb['mb_ordinal']}: "
                          f"{mb_doc['keys']} vs {exp_mb['keys']}")
                for ks_doc, exp_site in zip(mb_doc["key_sites"], exp_mb["sites"]):
                    for field_name in ("shard_id", "shard_offset", "global_step",
                                       "mb_ordinal", "consumption_position", "perm_position"):
                        if ks_doc.get(field_name) != exp_site[field_name]:
                            coord_mismatch += 1
    check("逐样本消费区间键序列与坐标全部一致", coord_mismatch == 0,
          f"比对样本位点 {sample_compared} 个，不一致 {coord_mismatch} 处")

    print("\n[2] 安全续训账本：键差集无重复无遗漏")
    preempted = load_jsonl(DATA / "ledger" / "ledger_preempted.jsonl")
    safe = load_jsonl(DATA / "ledger" / "ledger_resume_safe.jsonl")
    baseline = load_jsonl(DATA / "ledger" / "ledger_baseline.jsonl")
    naive = load_jsonl(DATA / "ledger" / "ledger_resume_naive.jsonl")
    backfill = load_jsonl(DATA / "ledger" / "ledger_backfill.jsonl")

    pre_keys = [r["key"] for r in preempted]
    safe_keys = [r["key"] for r in safe]
    pre_set, safe_set = set(pre_keys), set(safe_keys)
    canonical_set = {row[4] for row in expected["all_rows"]}
    check("抢占前账本无账本内重复键", len(pre_keys) == len(pre_set),
          f"{len(pre_keys)} 行 / {len(pre_set)} 唯一")
    check("安全续训账本无账本内重复键", len(safe_keys) == len(safe_set),
          f"{len(safe_keys)} 行 / {len(safe_set)} 唯一")
    check("重启前后键交集为空（无重复消费）", not (pre_set & safe_set),
          f"交集 {len(pre_set & safe_set)} 键")
    union = pre_set | safe_set
    check("两次运行并集恰为全量计划键（无遗漏、无外来键）", union == canonical_set,
          f"并集 {len(union)} / 计划 {len(canonical_set)}；缺 {len(canonical_set - union)}，多 {len(union - canonical_set)}")

    print("\n[3] 消费顺序逐 rank 比对（账本顺序 == 独立计划切片）")
    for rank in range(int(config["world_size"])):
        exp_rows = [
            row for row in expected["all_rows"] if row[0] == rank
        ]
        exp_pre = [row[4] for row in exp_rows if row[2] < 14]
        exp_safe = [row[4] for row in exp_rows if 14 <= row[2] < 24]
        act_pre = [r["key"] for r in preempted if r["rank"] == rank]
        act_safe = [r["key"] for r in safe if r["rank"] == rank]
        check(f"rank {rank} 抢占前段序列一致（ordinal 0..13）", act_pre == exp_pre,
              f"{len(act_pre)} vs {len(exp_pre)}")
        check(f"rank {rank} 安全续训段序列一致（ordinal 14..23）", act_safe == exp_safe,
              f"{len(act_safe)} vs {len(exp_safe)}")

    print("\n[4] 粗粒度重启（naive）首个重叠分歧独立定位")
    naive_overlap_keys = [r["key"] for r in naive if r["key"] in pre_set]
    check("naive 账本存在受控重叠且数量为 16 键次", len(naive_overlap_keys) == 16,
          f"重叠记录 {len(naive_overlap_keys)} 条 / 唯一 {len(set(naive_overlap_keys))}")
    first_overlap_record = next(r for r in naive if r["key"] in pre_set)
    exp_first_naive = next(
        row for row in expected["all_rows"]
        if row[0] == 0 and row[2] == 12 and row[3] == 0
    )
    check(
        "首个重叠键与独立计算器预测一致",
        first_overlap_record["key"] == exp_first_naive[4],
        f"账本={first_overlap_record['key']} 预测={exp_first_naive[4]}",
    )
    check(
        "首个重叠坐标定位到 step3/mb0/rank0/shard-02#0",
        (first_overlap_record["global_step"], first_overlap_record["mb_index"],
         first_overlap_record["rank"], first_overlap_record["shard_id"],
         first_overlap_record["shard_offset"]) == (3, 0, 0, "shard-02", 0),
        f"实际 @step {first_overlap_record['global_step']} mb {first_overlap_record['mb_index']} "
        f"rank {first_overlap_record['rank']} {first_overlap_record['shard_id']}#"
        f"{first_overlap_record['shard_offset']}",
    )
    diff_doc = load_json(OUT / "ledger_diff.json")
    naive_result = diff_doc["comparisons"]["naive_coarse_restart_overlap"]
    kernel_divergence = naive_result["first_divergence"]
    kernel_first = kernel_divergence["coordinate"]
    check("内核 ledger 动作定位的首个分歧与独立计算器一致",
          kernel_divergence["key"] == first_overlap_record["key"]
          and kernel_first["global_step"] == 3
          and kernel_first["shard_id"] == "shard-02",
          json.dumps(kernel_first, ensure_ascii=False))
    safe_result = diff_doc["comparisons"]["safe_resume_exactly_once"]
    check("ledger_diff 中 safe 比对无重复无遗漏且期望通过",
          safe_result["no_duplication"] and safe_result["no_omission"]
          and safe_result["expectation_pass"])

    print("\n[5] 首个缺失位点定位能力（内存构造截断续训账本）")
    truncated = [r for r in safe if not (r["rank"] == 1 and r["mb_ordinal"] == 18
                                         and r["consumption_position"] == 0)]
    covered = {r["key"] for r in preempted} | {r["key"] for r in truncated}
    first_missing_row = next(row for row in expected["all_rows"] if row[4] not in covered)
    removed_key = next(
        r["key"] for r in safe
        if r["rank"] == 1 and r["mb_ordinal"] == 18 and r["consumption_position"] == 0
    )
    check("截断账本后独立定位到首个缺失键", first_missing_row[4] == removed_key,
          f"缺失 {first_missing_row[4]} @rank {first_missing_row[0]} step {first_missing_row[1]} "
          f"mb ordinal {first_missing_row[2]}")

    print("\n[6] 续训段 vs 未中断基线对应段逐键比对")
    baseline_seg = [r for r in baseline if 14 <= int(r["mb_ordinal"]) < 24]
    check("基线段与安全续训段行数相同", len(baseline_seg) == len(safe) == 80,
          f"baseline={len(baseline_seg)} resume={len(safe)}")
    for rank in range(int(config["world_size"])):
        base_seq = [r["key"] for r in baseline_seg if r["rank"] == rank]
        resume_seq = [r["key"] for r in safe if r["rank"] == rank]
        check(f"rank {rank} 续训段与基线段逐键顺序一致", base_seq == resume_seq)
    compare_doc = load_json(OUT / "resume_compare.json")
    check("compare 产物序列/重放/指标指纹均一致",
          compare_doc["sequence_matches"] and compare_doc["plan_replay_matches"]
          and compare_doc["metrics"]["fingerprint_match"])

    print("\n[7] 晚到补传片段与回填账本")
    pre_keys_by_shard = {s["shard_id"]: set(s["keys"]) for s in pre_index["shards"]}
    late_expected = []
    for shard in post_index["shards"]:
        late_expected.extend(k for k in shard["keys"] if k not in pre_keys_by_shard[shard["shard_id"]])
    backfill_set = {r["key"] for r in backfill}
    check("抢占后追加键共 9 个且全部进入回填账本",
          len(late_expected) == 9 and set(late_expected) == backfill_set,
          f"追加 {len(late_expected)} / 回填账本 {len(backfill_set)}")
    check("补传键未被抢占前或安全续训账本消费",
          not (backfill_set & pre_set) and not (backfill_set & safe_set))
    report_doc = load_json(OUT / "recovery_report.json")
    listed = set(report_doc["late_arrivals"]["skipped_retransmission_keys"])
    check("恢复报告列出全部被跳过补传键", listed == set(late_expected),
          f"报告 {len(listed)} / 实际 {len(late_expected)}")
    flagged = {
        wid
        for shard in report_doc["late_arrivals"]["shards"]
        for wid in shard["window_impact"]["newly_flagged_windows"]
    }
    check("晚到桨频尖峰窗口被识别为新触发异常",
          {"20261120T0621", "20261120T0619"} <= flagged, str(sorted(flagged)))
    for artifact in ("recovery_report.md", "resume_compare.md", "rank_assignment.json", "sites.csv"):
        check(f"产物存在: out/{artifact}", (OUT / artifact).exists())

    print("\n[8] 可重复性：独立计算器两次展开指纹一致")
    again = independent_expand(config, pre_index)
    check("重复独立展开序列指纹相同", again["sequence_hash"] == expected["sequence_hash"])

    print("\n" + "=" * 64)
    if failures:
        print(f"ACCEPTANCE RESULT: FAIL — {len(failures)} 项检查失败 / 共 {checks_run} 项")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print(f"ACCEPTANCE RESULT: PASS — 全部 {checks_run} 项独立检查通过")
    print("结论：消费区间逐样本一致；安全续训无重复无遗漏；首个分歧可定位；")
    print("      续训段与未中断基线逐键一致且桨频指标指纹相同。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
