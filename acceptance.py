"""验收脚本（对应题面验收标准）：
  1. 独立参考实现逐秒核对带宽估计与拥塞窗口
     （带宽骤降、丢包突发、多站场同时拥塞样本）；
  2. 带宽骤降、丢包突发样本检验时限裁决与瓶颈定位；
  3. 参数调整 / 事件变化后增量重算与全量重算逐秒一致；
  4. 版本化快照在采样被覆盖后仍可回溯。
"""
from __future__ import annotations

import shutil
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

import numpy as np

from railflow.bandwidth import estimate_link
from railflow.congestion import CongestionParams, simulate_flow
from railflow.incremental import incremental_compute
from railflow.model import STATIONS, TrainEvent
from railflow.pipeline import Config, compute_all, results_equal
from railflow.reference import RefRenoFlow, compare_series, ref_estimate_link
from railflow.snapshots import list_snapshots, load_snapshot, save_snapshot


def check_reference_cross() -> list:
    """验收 1：主实现 vs 独立参考实现，逐秒比对带宽估计与拥塞窗口。"""
    diffs = []
    T = 300

    # (a) 人工构造带宽骤降样本
    bw = np.full(T, 50.0)
    bw[100:160] = 8.0
    rtt = np.full(T, 20.0)
    est_m, flag_m, _, _ = estimate_link(bw, rtt, 5)
    est_r, flag_r = ref_estimate_link(bw.tolist(), rtt.tolist(), 5)
    diffs += compare_series("带宽骤降.带宽估计", est_m.tolist(), est_r, ctx="link=D1")
    diffs += compare_series("带宽骤降.估计标记", flag_m.tolist(), flag_r, ctx="link=D1")

    # (b) 人工构造丢包突发样本 -> 拥塞窗口比对
    params = CongestionParams()
    pbw = np.full(T, 40.0)
    prtt = np.full(T, 25.0)
    ploss = np.zeros(T, dtype=bool)
    ploss[70:80] = True
    tr_m = simulate_flow(pbw, prtt, ploss, params)
    tr_r = RefRenoFlow(params).run(pbw.tolist(), prtt.tolist(), ploss.tolist())
    phase = tr_m["phase"].tolist()
    for key in ("cwnd", "ssthresh", "inflight", "rate"):
        diffs += compare_series(
            f"丢包突发.{key}", tr_m[key].tolist(), tr_r[key], ctx="flow=F1", extra=phase
        )
    diffs += compare_series("丢包突发.phase", phase, tr_r["phase"], ctx="flow=F1")

    # (c) 多站场同时拥塞样本（默认确定性样本，含 240-280s 并发拥塞）
    cfg = Config()
    res = compute_all(cfg)
    for lid, s in res.samples.items():
        est_m, flag_m, _, _ = estimate_link(
            s.bw, s.rtt, cfg.est_window, cfg.spike_factor, cfg.spike_baseline
        )
        est_r, flag_r = ref_estimate_link(
            s.bw.tolist(), s.rtt.tolist(), cfg.est_window,
            cfg.spike_factor, cfg.spike_baseline,
        )
        diffs += compare_series("多站场.带宽估计", est_m.tolist(), est_r, ctx=f"link={lid}")
        diffs += compare_series("多站场.估计标记", flag_m.tolist(), flag_r, ctx=f"link={lid}")
    for st in STATIONS:
        tr = res.traces[st]
        ref = RefRenoFlow(cfg.congestion).run(
            tr["path_bw"].tolist(), tr["path_rtt"].tolist(), tr["path_loss"].tolist()
        )
        ph = tr["phase"].tolist()
        for key in ("cwnd", "ssthresh", "inflight", "rate"):
            diffs += compare_series(
                f"多站场.{key}", tr[key].tolist(), ref[key], ctx=f"flow={st}", extra=ph
            )
        diffs += compare_series("多站场.phase", ph, ref["phase"], ctx=f"flow={st}")
    return diffs


def check_adjudication() -> tuple:
    """验收 2：带宽骤降 / 丢包突发样本上的时限裁决与瓶颈定位。"""
    res = compute_all(Config())
    late = res.late_entries()
    problems = []
    if not late:
        problems.append("样本未产生任何超时消息，场景构造失效")
        return problems, res
    s3_late = [e for e in late if e["station"] == "S3"]
    s2_late = [e for e in late if e["station"] == "S2"]
    if not any(e["bottleneck_link"] == "L3" for e in s3_late):
        problems.append("带宽骤降：S3 超时消息未定位到瓶颈跳 L3")
    if not any(e["cause"] == "窗口回退" for e in s2_late):
        problems.append("丢包突发：S2 超时消息未归因为窗口回退")
    if not any(e["cause"] == "链路容量不足" for e in late):
        problems.append("整车确报大报文未归因为链路容量不足")
    if not any(e["cause"] == "带宽估计过低" for e in late):
        problems.append("拥塞挤占场景未归因为带宽估计过低")
    for e in late:
        if not (e["bottleneck_link"] and e["cause"] and e["evidence"]):
            problems.append(f"消息 {e['mid']} 缺少瓶颈定位依据")
    return problems, res


def check_incremental() -> list:
    """验收 3：参数调整 / 事件变化后，增量重算与全量重算逐秒一致。"""
    problems = []
    base_cfg = Config()
    prev = compute_all(base_cfg)

    cases = []
    # (a) 拥塞算法参数调整
    cases.append((
        "拥塞参数调整(beta=0.35, recovery_hold=5)",
        replace(base_cfg, congestion=replace(base_cfg.congestion, beta=0.35, recovery_hold=5)),
    ))
    # (b) 带宽估计窗口长度调整
    cases.append(("估计窗口调整(5->9)", replace(base_cfg, est_window=9)))
    # (c) 车列到发事件变化（追加 S2 到发事件）
    new_events = tuple(base_cfg.resolved_events()) + (
        TrainEvent("EV9", "S2", "arrival", 260, 15, 24, 70),
    )
    cases.append(("到发事件变化(+EV9@S2)", replace(base_cfg, events=new_events)))

    for name, new_cfg in cases:
        inc, report = incremental_compute(prev, new_cfg)
        full = compute_all(new_cfg)
        diffs = results_equal(inc, full)
        if diffs:
            problems.append(f"{name}: 增量与全量不一致 -> {diffs[:5]}")
        if not report["affected_stations"] and not report["affected_links"]:
            problems.append(f"{name}: 影响报告为空")
    # 事件变化应只影响 S1/S2（共用 L5），S3/S4 沿用
    _, report = incremental_compute(prev, cases[2][1])
    if set(report["reused_stations"]) != {"S3", "S4"}:
        problems.append(f"事件变化的影响范围异常: {report}")
    return problems


def check_snapshot() -> list:
    """验收 4：快照版本化与采样覆盖后的回溯能力。"""
    problems = []
    root = Path(tempfile.mkdtemp(prefix="railflow_snap_"))
    try:
        res_v1 = compute_all(Config())
        v1 = save_snapshot(res_v1, root, note="基线")
        # 参数调整生成第二版
        cfg2 = replace(Config(), congestion=replace(CongestionParams(), beta=0.35))
        res_v2, _ = incremental_compute(res_v1, cfg2)
        v2 = save_snapshot(res_v2, root, note="beta=0.35")
        if (v1, v2) != ("v001", "v002"):
            problems.append(f"版本标识异常: {v1}, {v2}")
        # 采样被覆盖（用不同事件重新计算并保存第三版）
        cfg3 = replace(Config(), events=tuple(Config().resolved_events())[:2])
        save_snapshot(compute_all(cfg3), root, note="采样覆盖")
        # 回溯 v1：窗口取值与裁决结论须与当时一致
        back = load_snapshot(root, v1)
        diffs = results_equal(back, res_v1)
        if diffs:
            problems.append(f"v1 回溯结果与当时不一致 -> {diffs[:5]}")
        if list_snapshots(root) != ["v001", "v002", "v003"]:
            problems.append("快照版本清单异常")
    finally:
        shutil.rmtree(root, ignore_errors=True)
    return problems


def main() -> int:
    print("== 验收 1：主实现 vs 独立参考实现（逐秒比对）==")
    diffs = check_reference_cross()
    if diffs:
        print(f"  失败，{len(diffs)} 处差异（前 10 条）：")
        for d in diffs[:10]:
            print("   ", d)
    else:
        print("  通过：带宽骤降 / 丢包突发 / 多站场拥塞样本逐秒一致")

    print("== 验收 2：时限裁决与瓶颈定位 ==")
    adj_problems, res = check_adjudication()
    late = res.late_entries()
    print(f"  超时消息 {len(late)}/{len(res.adjudication)} 条")
    for e in late[:8]:
        print(
            f"    {e['mid']} {e['station']} 释放={e['release']}s "
            f"完成={e['completion']:.1f}s 瓶颈={e['bottleneck_link']} 原因={e['cause']}"
        )
    if adj_problems:
        for p in adj_problems:
            print("   失败:", p)
    else:
        print("  通过：超时清单与瓶颈归因符合场景预期")

    print("== 验收 3：增量重算 vs 全量重算 ==")
    inc_problems = check_incremental()
    if inc_problems:
        for p in inc_problems:
            print("   失败:", p)
    else:
        print("  通过：参数调整 / 事件变化后增量与全量逐秒一致")

    print("== 验收 4：版本化快照回溯 ==")
    snap_problems = check_snapshot()
    if snap_problems:
        for p in snap_problems:
            print("   失败:", p)
    else:
        print("  通过：采样覆盖后可按版本回溯窗口取值与裁决结论")

    failed = bool(diffs or adj_problems or inc_problems or snap_problems)
    print("验收结果:", "未通过" if failed else "全部通过")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
