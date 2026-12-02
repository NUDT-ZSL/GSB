#!/usr/bin/env python3
"""固定种子的确定性样本生成器（仅标准库）。

在 --out 指定目录下生成多组场景，每组含:
  wal_segments.json / checkpoints.json / replicas.json / recovery_window.json / manifest.json
"""

import argparse
import json
import os
import random

SEED = 20261203


def write_scenario(root, name, payload):
    scenario_dir = os.path.join(root, name)
    os.makedirs(scenario_dir, exist_ok=True)
    for filename, data in payload.items():
        with open(os.path.join(scenario_dir, filename), "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")


def seg(segno, start, end, archived, archived_at=None):
    return {
        "segno": segno,
        "start_lsn": start,
        "end_lsn": end,
        "archived": archived,
        "archived_at": archived_at,
    }


def handcrafted_base():
    """验收主场景：段号 1..7，seg8 缺失（断链），seg10 出现（同时形成 LSN 空洞）。"""
    segments = [
        seg(1, 1000, 1999, True, "2026-12-02T22:05:00Z"),
        seg(2, 2000, 2999, True, "2026-12-02T22:10:00Z"),
        seg(3, 3000, 3999, False, None),
        seg(4, 4000, 4999, True, "2026-12-02T22:20:00Z"),
        seg(5, 5000, 5999, True, "2026-12-02T22:25:00Z"),
        seg(6, 6000, 6999, True, "2026-12-02T22:30:00Z"),
        seg(7, 7000, 7999, True, "2026-12-02T22:35:00Z"),
        seg(10, 9000, 9999, True, "2026-12-02T22:50:00Z"),
    ]
    checkpoints = [
        {"checkpoint_lsn": 3500, "segment": 3},
        {"checkpoint_lsn": 5500, "segment": 5},
    ]
    replicas = [
        {"name": "north-ro", "replay_lsn": 6000, "active_slot": False, "restart_lsn": 6000},
        {"name": "west-lag", "replay_lsn": 2500, "active_slot": True, "restart_lsn": 2400},
        {
            "name": "south-silent",
            "replay_lsn": None,
            "active_slot": False,
            "restart_lsn": None,
        },
    ]
    window = {
        "window_lower_time": "2026-12-01T22:00:00Z",
        "window_lower_lsn": 4500,
    }
    return segments, checkpoints, replicas, window


def mutation_one(segments, checkpoints, replicas, window):
    """变更 1：seg3 归档补齐。M 不变，仅 seg3 判定核心变化。"""
    new_segments = [
        dict(item) if item["segno"] != 3 else
        seg(3, 3000, 3999, True, "2026-12-03T02:00:00Z")
        for item in segments
    ]
    return new_segments, checkpoints, replicas, window


def mutation_two(segments, checkpoints, replicas, window):
    """变更 2：滞后副本 west-lag 追赶到 replay=4000（BR-1a 等位点）。"""
    new_replicas = [
        dict(item) if item["name"] != "west-lag" else
        {"name": "west-lag", "replay_lsn": 4000, "active_slot": False, "restart_lsn": 4000}
        for item in replicas
    ]
    return segments, checkpoints, new_replicas, window


def boundary_scenario():
    """边界等号场景：集中验证 BR-1a / BR-2 / BR-4 / BR-5。"""
    segments = [
        seg(1, 100, 199, True, "2026-12-02T22:05:00Z"),
        seg(2, 200, 299, True, "2026-12-02T22:10:00Z"),
        seg(3, 300, 399, True, "2026-12-02T22:15:00Z"),
        seg(4, 400, 499, True, "2026-12-02T22:20:00Z"),
        seg(5, 500, 599, True, "2026-12-02T22:25:00Z"),
    ]
    checkpoints = [
        {"checkpoint_lsn": 300, "segment": 3},  # 检查点 LSN 恰为 seg3 起点（BR-2）
    ]
    replicas = [
        # replay=299 恰为 seg2 末尾：BR-4 等号不算越过，seg2 保留
        {"name": "eq-edge", "replay_lsn": 299, "active_slot": False, "restart_lsn": 299},
    ]
    window = {
        "window_lower_time": "2026-12-01T22:00:00Z",
        "window_lower_lsn": 200,  # 恰为 seg2 起点；BR-5 下 seg1 可回收、seg2 保留
    }
    return segments, checkpoints, replicas, window


def rng_scenario(rng):
    """RNG 大段场景：含段号断链 + LSN 空洞、未归档段与多种副本状态。"""
    segments = []
    segnos = [1, 2, 3, 4, 5, 6, 7, 10, 11]  # 8,9 段号断链
    cursor = 10000
    for index, segno in enumerate(segnos):
        span = 10000
        if segno == 10:
            cursor += 20000  # 额外 LSN 空洞
        start = cursor
        end = cursor + span - 1
        cursor = end + 1
        # 确定性归档抖动：第 4 个物理段保持未归档
        archived = index not in (3,)
        jitter_minute = rng.randint(0, 40)
        segments.append(
            seg(
                segno,
                start,
                end,
                archived,
                f"2026-12-02T22:{jitter_minute:02d}:00Z" if archived else None,
            )
        )
    checkpoints = [
        {"checkpoint_lsn": 25000, "segment": 2},
        {"checkpoint_lsn": 65000, "segment": 6},
    ]
    replicas = [
        {"name": "central-ro", "replay_lsn": 80000, "active_slot": False, "restart_lsn": 80000},
        {"name": "branch-lag", "replay_lsn": 45000, "active_slot": True, "restart_lsn": 44000},
        # 从未上报且无活跃槽：RP-4 不参与最小值
        {"name": "mobile-standby", "replay_lsn": None, "active_slot": False, "restart_lsn": None},
    ]
    window = {
        "window_lower_time": "2026-12-01T22:00:00Z",
        "window_lower_lsn": 70000,
    }
    return segments, checkpoints, replicas, window


def replica_rules_scenario():
    """覆盖 RP-2（活跃槽 restart_lsn）与 RP-3（活跃槽但 restart 缺失取最早段）。"""
    segments = [
        seg(1, 500, 1499, True, "2026-12-02T22:05:00Z"),
        seg(2, 1500, 2499, True, "2026-12-02T22:10:00Z"),
        seg(3, 2500, 3499, True, "2026-12-02T22:15:00Z"),
    ]
    checkpoints = [{"checkpoint_lsn": 3000, "segment": 3}]
    replicas = [
        # RP-2：未上报 replay，活跃槽 restart=1800 参与最小值
        {"name": "slot-only", "replay_lsn": None, "active_slot": True, "restart_lsn": 1800},
        # RP-3：未上报 replay，活跃槽但 restart 缺失，保守取最早段起点 500
        {"name": "slot-no-restart", "replay_lsn": None, "active_slot": True, "restart_lsn": None},
    ]
    window = {
        "window_lower_time": "2026-12-01T22:00:00Z",
        "window_lower_lsn": 3200,
    }
    return segments, checkpoints, replicas, window


def rng_advanced(segments, checkpoints, replicas, window):
    """RNG 场景推进：未归档段补齐、滞后副本前进、恢复窗口前移。"""
    new_segments = [
        dict(item) if item["segno"] != 4 else
        seg(4, item["start_lsn"], item["end_lsn"], True, "2026-12-03T02:10:00Z")
        for item in segments
    ]
    new_replicas = [
        dict(item) if item["name"] != "branch-lag" else
        {"name": "branch-lag", "replay_lsn": 95000, "active_slot": True, "restart_lsn": 94000}
        for item in replicas
    ]
    new_window = dict(window)
    new_window["window_lower_lsn"] = 90000
    new_window["window_lower_time"] = "2026-12-02T22:00:00Z"
    return new_segments, checkpoints, new_replicas, new_window


def malformed_payloads():
    good_segment = seg(1, 1000, 1999, True, "2026-12-02T22:05:00Z")
    return {
        "malformed_e1001_start_gt_end": (
            [good_segment, seg(2, 3000, 2500, True, "2026-12-02T22:10:00Z")],
            [{"checkpoint_lsn": 1500, "segment": 1}],
            [{"name": "r1", "replay_lsn": 1800, "active_slot": False, "restart_lsn": 1800}],
            {"window_lower_time": "t0", "window_lower_lsn": 1200},
        ),
        "malformed_e1002_overlap": (
            [
                good_segment,
                seg(2, 1800, 2799, True, "2026-12-02T22:10:00Z"),
            ],
            [{"checkpoint_lsn": 1500, "segment": 1}],
            [{"name": "r1", "replay_lsn": 2000, "active_slot": False, "restart_lsn": 2000}],
            {"window_lower_time": "t0", "window_lower_lsn": 1200},
        ),
        "malformed_e1003_checkpoint_outside": (
            [good_segment, seg(2, 2000, 2999, True, "2026-12-02T22:10:00Z")],
            [{"checkpoint_lsn": 9500, "segment": 2}],
            [{"name": "r1", "replay_lsn": 2500, "active_slot": False, "restart_lsn": 2500}],
            {"window_lower_time": "t0", "window_lower_lsn": 1200},
        ),
        "malformed_e1004_window_too_low": (
            [good_segment, seg(2, 2000, 2999, True, "2026-12-02T22:10:00Z")],
            [{"checkpoint_lsn": 1500, "segment": 1}],
            [{"name": "r1", "replay_lsn": 2500, "active_slot": False, "restart_lsn": 2500}],
            {"window_lower_time": "t0", "window_lower_lsn": 500},
        ),
        "malformed_multi_errors": (
            # 同时命中 E1001（起始>结束）与 E1004（窗口下界过低）
            [good_segment, seg(2, 3000, 2500, False, None)],
            [{"checkpoint_lsn": 1500, "segment": 1}],
            [{"name": "r1", "replay_lsn": 1800, "active_slot": False, "restart_lsn": 1800}],
            {"window_lower_time": "t0", "window_lower_lsn": 100},
        ),
    }


def build_payload(segments, checkpoints, replicas, window, note):
    return {
        "wal_segments.json": segments,
        "checkpoints.json": checkpoints,
        "replicas.json": replicas,
        "recovery_window.json": window,
        "manifest.json": {
            "seed": SEED,
            "note": note,
            "lsn_unit": "integer log sequence number",
            "rulebook_version": "1.0",
        },
    }


def main():
    parser = argparse.ArgumentParser(description="生成确定性 WAL 判定样本")
    parser.add_argument("--out", default="data", help="样本输出根目录")
    args = parser.parse_args()

    rng = random.Random(SEED)
    base = handcrafted_base()
    write_scenario(args.out, "handcrafted", build_payload(*base, "手工推导主场景"))
    write_scenario(
        args.out,
        "handcrafted_m1",
        build_payload(*mutation_one(*base), "增量变更1：seg3 归档补齐"),
    )
    m1 = mutation_one(*base)
    write_scenario(
        args.out,
        "handcrafted_m2",
        build_payload(*mutation_two(*m1), "增量变更2：west-lag 追赶到 4000"),
    )
    write_scenario(
        args.out,
        "boundary",
        build_payload(*boundary_scenario(), "边界等号规则场景"),
    )
    write_scenario(
        args.out,
        "replica_rules",
        build_payload(*replica_rules_scenario(), "RP-2/RP-3 副本可用性规则场景"),
    )
    rng_base = rng_scenario(rng)
    write_scenario(args.out, "rng_base", build_payload(*rng_base, "固定种子 RNG 基础场景"))
    write_scenario(
        args.out,
        "rng_advanced",
        build_payload(*rng_advanced(*rng_base), "RNG 场景增量推进"),
    )
    for name, payload in malformed_payloads().items():
        write_scenario(args.out, name, build_payload(*payload, f"非法输入场景 {name}"))
    print(f"样本已生成到 {os.path.abspath(args.out)}（seed={SEED}）")


if __name__ == "__main__":
    main()
