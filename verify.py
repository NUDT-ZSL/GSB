"""验收核对：以样本真值检验对齐结果、配对剔除与局部重算一致性。"""
import json
import os
import sys

from alignment.clockfit import build_out_of_tolerance
from alignment.loader import load_sample
from alignment.pipeline import local_recompute, run
from align import dump_json

ROOT = os.path.dirname(os.path.abspath(__file__))
OFFSET_TOL_MS = 20.0
DRIFT_TOL_PPM = 50.0

checks = []


def check(name, ok, detail=""):
    checks.append((name, bool(ok), detail))
    print("%s %s %s" % ("PASS" if ok else "FAIL", name, detail))


def truth_clock(truth):
    """由真值参数推出观测模型 d = c0 + c1 * t_video 的真值系数。"""
    m = truth["clock_model"]
    p = m["drift_ppm"] * 1e-6
    c0 = (m["accel_start_local_ms"] - m["video_start_local_ms"] * p
          + (m["video_start_true_s"] - m["accel_start_true_s"])
          * 1000.0 * (1.0 + p))
    return c0, m["drift_ppm"]


def video_time_ms(truth, t_true_s):
    m = truth["clock_model"]
    return m["video_start_local_ms"] + (t_true_s - m["video_start_true_s"]) * 1000.0


def accel_time_ms(truth, t_true_s):
    m = truth["clock_model"]
    return (m["accel_start_local_ms"]
            + (t_true_s - m["accel_start_true_s"]) * 1000.0
            * (1.0 + m["drift_ppm"] * 1e-6))


def main():
    with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as f:
        cfg = json.load(f)
    sample = load_sample(os.path.join(ROOT, cfg["sample_dir"]))
    truth = sample["ground_truth"]
    events_true = truth["impact_events_true_s"]
    cases = truth["injected_cases"]
    c0_true, drift_true = truth_clock(truth)

    result = run(sample, cfg)
    summary = result["summary"]

    # 1. 偏移与漂移率估计核对真值
    check("偏移估计", abs(summary["offset_ms"] - c0_true) <= OFFSET_TOL_MS,
          "估计 %.3f 真值 %.3f" % (summary["offset_ms"], c0_true))
    check("漂移率估计", abs(summary["drift_ppm"] - drift_true) <= DRIFT_TOL_PPM,
          "估计 %.3f 真值 %.3f" % (summary["drift_ppm"], drift_true))

    # 2. 事件检测数量（24 真值 - 1 漏采 + 1 误检，两路各 24）
    check("振动事件数", summary["vib_event_count"] == 24,
          str(summary["vib_event_count"]))
    check("画面事件数", summary["video_event_count"] == 24,
          str(summary["video_event_count"]))

    # 3. 注入案例：漏检与误检的配对结果与原因类别
    t_miss_video = accel_time_ms(truth, events_true[cases["miss_video_event_index"]])
    miss_vib = [e for e in result["unmatched"]["vib"]
                if abs(e["time_ms"] - t_miss_video) <= 50
                and e["reason"] == "no_candidate_in_window"]
    check("视频漏采事件未配对且原因正确", len(miss_vib) == 1)

    t_miss_accel = video_time_ms(truth, events_true[cases["miss_accel_event_index"]])
    miss_vid = [e for e in result["unmatched"]["video"]
                if abs(e["time_ms"] - t_miss_accel) <= 50
                and e["reason"] == "no_candidate_in_window"]
    check("惯导漏检事件未配对且原因正确", len(miss_vid) == 1)

    spu_vid = [e for e in result["unmatched"]["video"]
               if abs(e["frame_idx"] - cases["spurious_video_frame"]) <= 1
               and e["reason"] == "candidate_occupied"]
    check("画面误检事件未配对且原因正确", len(spu_vid) == 1)

    spu_vib = [e for e in result["unmatched"]["vib"]
               if abs(e["sample_idx"] - cases["spurious_accel_sample"]) <= 3
               and e["reason"] == "candidate_occupied"]
    check("振动误检事件未配对且原因正确", len(spu_vib) == 1)

    # 4. 误配剔除：错位注入的配对被 MAD 剔除且保留原始观测
    outliers = result["outliers"]
    check("离群配对数量", len(outliers) == 1, str(len(outliers)))
    if outliers:
        out = outliers[0]
        t_mis = video_time_ms(truth, events_true[cases["misalign_event_index"]])
        check("离群配对对应错位事件",
              abs(out["video_time_ms"] - (t_mis + cases["misalign_shift_ms"])) <= 40,
              "video_time_ms=%d" % out["video_time_ms"])
        resid_model = out["observation_ms"] - (
            summary["offset_ms"] + summary["drift_ppm"] * 1e-6
            * out["video_time_ms"])
        check("离群配对原始观测偏差约等于错位量",
              abs(abs(resid_model) - cases["misalign_shift_ms"]) <= 100,
              "偏差 %.1f ms" % resid_model)

    # 5. 残差分布与超差片段
    stats = result["residuals"]
    check("内点残差中位数", abs(stats["median_ms"]) <= 25,
          "%.3f ms" % stats["median_ms"])
    check("内点残差最大绝对值在容差内",
          max(abs(stats["min_ms"]), abs(stats["max_ms"]))
          <= cfg["residual"]["tolerance_ms"],
          "[%d, %d] ms" % (stats["min_ms"], stats["max_ms"]))
    oot = result["out_of_tolerance"]
    check("超差片段数量", len(oot) == 1, str(len(oot)))
    if oot:
        check("超差片段方向与类型",
              oot[0]["direction"] == "vib_ahead"
              and oot[0]["type"] == "constant_offset"
              and oot[0]["residual_sign"] == "negative",
              str({k: oot[0][k] for k in ("direction", "type",
                                          "residual_sign")}))

    # 6. 校正时刻单调性
    check("无单调性告警", len(result["monotonicity_warnings"]) == 0)

    # 7. 超差分类器：合成漂移型残差应判为 drift
    synthetic = []
    for i in range(5):
        synthetic.append({
            "pair_seq": i + 1, "pair_id": "T%04d" % i,
            "residual_ms": 60 + 40 * i,
            "corrected_video_ms": 10000 + 10000 * i,
        })
    seg = build_out_of_tolerance(synthetic, 50)
    check("漂移型偏差分类", len(seg) == 1 and seg[0]["type"] == "drift",
          seg[0]["type"] if seg else "无片段")

    # 8. 确定性：同一输入两次运行逐字节一致
    path_a = os.path.join(ROOT, "output", "_determinism_a.json")
    path_b = os.path.join(ROOT, "output", "_determinism_b.json")
    dump_json(run(sample, cfg), path_a)
    dump_json(run(sample, cfg), path_b)
    with open(path_a, "rb") as fa, open(path_b, "rb") as fb:
        identical = fa.read() == fb.read()
    os.remove(path_a)
    os.remove(path_b)
    check("多次运行逐字节一致", identical)

    # 9. 启动时刻修订：局部重算与全量重算逐事件一致
    with open(os.path.join(ROOT, "config_revision.json"),
              encoding="utf-8") as f:
        cfg_rev = json.load(f)
    revision = cfg_rev["start_time_revision"]
    full, local = local_recompute(sample, cfg_rev, revision)
    cmp_ = local["comparison"]
    check("局部重算比对配对数", cmp_["compared_pairs"] == 22,
          str(cmp_["compared_pairs"]))
    check("局部与全量逐事件一致",
          cmp_["consistent"] and cmp_["divergent_pairs"] == 0
          and cmp_["first_divergence"] is None)
    delta = (revision["new_start_time_ms"] - revision["old_start_time_ms"])
    check("修订后偏移估计",
          abs(full["summary"]["offset_ms"] - (c0_true + delta))
          <= OFFSET_TOL_MS,
          "估计 %.3f 期望 %.3f" % (full["summary"]["offset_ms"],
                                   c0_true + delta))

    failed = [c for c in checks if not c[1]]
    print("\n共 %d 项核对，失败 %d 项" % (len(checks), len(failed)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
