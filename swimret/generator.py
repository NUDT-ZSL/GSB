"""固定种子数据集生成器与逐字段相关性真值。

同一种子下：片段原始元数据、查询文本、人工等级与真值配对全部逐字节可复现。
数据集刻意包含：泳姿别称/大小写混写、周期短语变体、分段计时部分区间、
划频/转身缺失、显式缺失标记，以及两组“元数据证据与人工真值背离”的
低置信查询场景（测量离群点 / 转身误报）。
"""
from __future__ import annotations

import hashlib
import json
import random
from pathlib import Path
from typing import Any, Optional

from . import DEFAULT_SEED
from .vocab import STROKE_ZH

GENERATOR_VERSION = "1.0.0"

# 各泳姿各分段的基准秒数（潜真值）
STROKE_SEGMENT_BASE: dict[str, dict[str, float]] = {
    "freestyle": {"25m": 13.4, "50m": 27.2, "100m": 57.8},
    "breaststroke": {"25m": 16.8, "50m": 33.0, "100m": 70.5},
    "backstroke": {"25m": 15.2, "50m": 30.1, "100m": 63.6},
    "butterfly": {"25m": 14.0, "50m": 28.6, "100m": 60.4},
    "medley": {"25m": 15.0, "50m": 30.0, "100m": 64.2},
}

CADENCE_BASE = {
    "freestyle": 54.0,
    "breaststroke": 46.0,
    "backstroke": 50.0,
    "butterfly": 56.0,
    "medley": 51.0,
}

_CN_DIGITS = "零一二三四五六七八九"


def to_cn_number(value: int) -> str:
    if value < 10:
        return _CN_DIGITS[value]
    if value == 10:
        return "十"
    if value < 20:
        return "十" + _CN_DIGITS[value - 10]
    tens, ones = divmod(value, 10)
    return _CN_DIGITS[tens] + "十" + (_CN_DIGITS[ones] if ones else "")


def _round1(value: float) -> float:
    return round(float(value) + 1e-9, 1)


def _round2(value: float) -> float:
    return round(float(value) + 1e-9, 2)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_json_bytes(doc: Any) -> bytes:
    return (json.dumps(doc, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


# 14 个场景：g0..g11 为常规方向核对锚点，g12/g13 为低置信挑战。
# 字段含义：
#  qid/text_builder 在阈值确定后生成原始描述；stroke/cycle 为槽位真值；
#  cond 描述计时/划频/转身条件；group 控制 4 个片段的构造。
def _scenario_specs() -> list[dict[str, Any]]:
    return [
        dict(qid="Q01", stroke="freestyle", cycle=3, kind="split", segment="50m",
             op="gt", delta_range=(2.8, 4.0), text="自由泳 第3周期，50米分段计时超过 {t} 秒，找计时异常的片段"),
        dict(qid="Q02", stroke="freestyle", cycle=5, kind="split", segment="100m",
             op="gt", delta_range=(4.8, 6.8), text="爬泳 周期5 100米分段大于 {t}s，计时异常"),
        dict(qid="Q03", stroke="freestyle", cycle=2, kind="split", segment="25m",
             op="gt", delta_range=(1.6, 2.5), text="FrEeStYlE 第2周期 25米 split time > {t}s"),
        dict(qid="Q04", stroke="breaststroke", cycle=4, kind="split", segment="50m",
             op="gt", delta_range=(2.8, 4.0), text="蛙泳 第4动作周期 50米分段计时超过 {t} 秒"),
        dict(qid="Q05", stroke="breaststroke", cycle=6, kind="split", segment="100m",
             op="gt", delta_range=(5.0, 7.0), text="蛙式 周期6 100米 分段计时高于 {t} 秒，疑似异常"),
        dict(qid="Q06", stroke="breaststroke", cycle=9, kind="split", segment="50m",
             op="lt", delta_range=(2.6, 3.8), text="蛙泳 第9周期 50米分段计时低于 {t} 秒的异常片段"),
        dict(qid="Q07", stroke="backstroke", cycle=1, kind="split", segment="50m",
             op="gt", delta_range=(2.6, 3.8), text="仰泳 第1周期 50米分段计时超过 {t}s"),
        dict(qid="Q08", stroke="backstroke", cycle=7, kind="split", segment="100m",
             op="between", delta_range=(5.0, 7.5), width=2.0,
             text="仰泳 第7周期 100米分段计时在 {lo} 到 {hi} 秒之间"),
        dict(qid="Q09", stroke="butterfly", cycle=10, kind="cadence", segment=None,
             op="gt", delta_range=(9.0, 13.0),
             text="蝶泳 第10周期 划频高于 {t} 次/分，划频异常片段"),
        dict(qid="Q10", stroke=None, cycle=8, kind="split", segment="100m",
             op="gt", delta_range=(4.5, 6.5), text="第8周期 100米分段计时超过 {t} 秒的异常"),
        dict(qid="Q11", stroke="medley", cycle=11, kind="turn", segment=None,
             op="turn_present", text="混合泳 第11周期 找带转身标记的片段"),
        dict(qid="Q12", stroke="medley", cycle=12, kind="split", segment="50m",
             op="between", delta_range=(2.8, 4.2), width=1.1,
             text="混合 第12周期 50米分段计时区间 {lo}~{hi} 秒"),
        # --- 低置信挑战 Q13：纯计时查询，元数据里的测量离群点排在第一，
        #     但人工真值显示该片段并不异常；真正异常的 C0050 排在其后。
        dict(qid="Q13", stroke=None, cycle=None, kind="split", segment="50m",
             op="gt", fixed_threshold=30.0, challenge="glitch_outlier",
             text="50米分段计时超过 {t} 秒的计时异常片段"),
        # --- 低置信挑战 Q14：划频 + 转身双条件，头名片段两项元数据均误报，
        #     真目标的转身标记在元数据中缺失。
        dict(qid="Q14", stroke="butterfly", cycle=14, kind="cadence_turn", segment=None,
             op="gt_turn", fixed_cadence_threshold=58.0, challenge="turn_false_positive",
             text="蝶泳 第14周期 划频高于 {t} 次/分 且需要有转身标记"),
    ]


STROKE_SURFACES: dict[str, list[str]] = {
    "freestyle": ["自由泳", " 自由泳 ", "Freestyle", "FREESTYLE", "FrEeStYlE", "爬泳", "FR", "free"],
    "breaststroke": ["蛙泳", "蛙式", "Breaststroke", "BREAST", "BrEaSt", "蛙", "BR"],
    "backstroke": ["仰泳", "仰式", "Backstroke", "BACK", "BaCk", "背泳", "BK"],
    "butterfly": ["蝶泳", "蝶式", "Butterfly", "FLY", "BuTtErFlY", "蝴蝶泳", "FL"],
    "medley": ["混合泳", "混合", "Medley", "IM", "MeDlEy", "个人混合泳"],
}

TURN_TRUE_SURFACES = ["有", "有转身", "yes", "true", "T", "带转身", "1", True]
TURN_FALSE_SURFACES = ["无", "无转身", "no", "false", "不带", "0", False]
TURN_MISSING_SURFACES = [None, "缺失", "unknown", "", "NA"]


def _cycle_surface(cycle: int, rng: random.Random) -> Any:
    choices = [
        cycle,
        f"第{cycle}周期",
        f"第{to_cn_number(cycle)}周期",
        f"Cycle {cycle}",
        f"周期{cycle}",
        f"C{cycle:02d}",
        f"第 {cycle} 个动作周期",
    ]
    return rng.choice(choices)


def _turn_surface(state: Optional[bool], rng: random.Random) -> Any:
    if state is True:
        return rng.choice(TURN_TRUE_SURFACES)
    if state is False:
        return rng.choice(TURN_FALSE_SURFACES)
    return rng.choice(TURN_MISSING_SURFACES)


def _segment_label(seg: str, style: int) -> str:
    if seg.endswith("m") and seg[:-1].isdigit():
        distance = seg[:-1]
        if style % 3 == 0:
            return f"{distance}米"
        if style % 3 == 1:
            return f"{distance}m"
        return f"{distance}M"
    return seg


def _render_split_value(value: float, style: int) -> Any:
    if style == 3:
        return f"{_round1(value):.1f}s"
    return _round1(value)


def _render_raw_clip(
    cid: str,
    ordinal: int,
    stroke: str,
    cycle: int,
    split_values: dict[str, float],
    cadence: Optional[float],
    turn: Optional[bool],
    missing_declared: list[str],
    rng: random.Random,
) -> dict[str, Any]:
    """按 5 种原始键名/值形态之一渲染一条原始元数据记录。"""
    style = ordinal % 5
    stroke_surface = rng.choice(STROKE_SURFACES[stroke])
    cycle_surface = _cycle_surface(cycle, rng)
    turn_surface = _turn_surface(turn, rng)
    cadence_surface: Any = _round1(cadence) if cadence is not None else None
    if cadence is not None and style == 3:
        cadence_surface = f"{_round1(cadence):.1f} 次/分"

    record: dict[str, Any] = {"clip_id": cid}
    if style == 0:
        record["stroke_label"] = stroke_surface
        record["cycle_no"] = cycle_surface
        record["split_times"] = {
            _segment_label(seg, style): _render_split_value(v, style)
            for seg, v in split_values.items()
        }
        record["stroke_rate"] = cadence_surface
        record["turn_flag"] = turn_surface
    elif style == 1:
        record["stroke"] = stroke_surface
        record["cycle"] = cycle_surface
        record["splits"] = [
            {"seg": _segment_label(seg, style), "time_s": _render_split_value(v, style)}
            for seg, v in split_values.items()
        ]
        record["cadence_spm"] = cadence_surface
        record["turn"] = turn_surface
    elif style == 2:
        record["swim_style"] = stroke_surface
        record["周期"] = cycle_surface
        record["分段计时"] = [
            {"label": _segment_label(seg, style), "seconds": _render_split_value(v, style)}
            for seg, v in split_values.items()
        ]
        record["划频"] = cadence_surface
        record["转身标记"] = turn_surface
    elif style == 3:
        record["stroke_type"] = stroke_surface
        record["action_cycle"] = cycle_surface
        record["seg_times"] = {
            _segment_label(seg, style): _render_split_value(v, style)
            for seg, v in split_values.items()
        }
        record["stroke_frequency"] = cadence_surface
        record["has_turn"] = turn_surface if turn is not None else rng.choice([None, "缺失", "NA"])
    else:
        record["style"] = stroke_surface
        record["cycle_index"] = cycle_surface
        record["split"] = [
            {"segment": _segment_label(seg, style), "time": _render_split_value(v, style)}
            for seg, v in split_values.items()
        ]
        record["rate_spm"] = cadence_surface
        record["turn_marker"] = turn_surface

    # 缺失模式的不规则登记：显式缺失标记 / 空值 / 键缺失
    for field in missing_declared:
        if field == "cadence":
            if rng.random() < 0.5:
                record.pop(
                    next((k for k in record if k in {"stroke_rate", "cadence_spm", "划频",
                                                     "stroke_frequency", "rate_spm"}), None),
                    None,
                )
            else:
                record[next(k for k in record if k in {"stroke_rate", "cadence_spm", "划频",
                                                       "stroke_frequency", "rate_spm"})] = rng.choice(
                    [None, "缺失", "NA", ""])
        elif field == "turn":
            turn_key = next(k for k in record if k in {"turn_flag", "turn", "转身标记",
                                                        "has_turn", "turn_marker"})
            if rng.random() < 0.5:
                record.pop(turn_key, None)
            else:
                record[turn_key] = rng.choice([None, "缺失", "unknown", ""])
    if missing_declared and rng.random() < 0.7:
        record["missing_fields"] = list(missing_declared)
    return record


def _condition_hard_satisfied(slot: dict[str, Any], latent: dict[str, Any]) -> bool:
    kind = slot["kind"]
    if kind == "split":
        value = latent["splits"].get(slot["segment"])
        if value is None:
            return False
        op = slot["op"]
        if op == "gt":
            return value > slot["threshold"]
        if op == "lt":
            return value < slot["threshold"]
        if op == "between":
            return slot["threshold"] <= value <= slot["threshold2"]
        return False
    if kind == "cadence":
        value = latent.get("cadence")
        if value is None:
            return False
        if slot["op"] == "gt":
            return value > slot["threshold"]
        if slot["op"] == "lt":
            return value < slot["threshold"]
        return False
    if kind == "turn":
        return latent.get("turn") is True
    if kind == "cadence_turn":
        cad_ok = latent.get("cadence") is not None and latent["cadence"] > slot["cadence_threshold"]
        turn_ok = latent.get("turn") is True
        return cad_ok and turn_ok
    return False


def _grade_for(spec: dict[str, Any], slot: dict[str, Any], latent: dict[str, Any]) -> int:
    """按人工标注口径给等级 0..3（依据潜真值，而非可能缺失/误报的元数据）。"""
    if spec.get("stroke") and latent["stroke"] != spec["stroke"]:
        return 0
    if spec.get("cycle") is not None and latent["cycle"] != spec["cycle"]:
        return 1 if spec.get("stroke") else 0
    conditions: list[bool] = []
    if slot["kind"] in ("split",):
        conditions.append(_condition_hard_satisfied(slot, latent))
    elif slot["kind"] == "cadence":
        conditions.append(_condition_hard_satisfied(slot, latent))
    elif slot["kind"] == "turn":
        conditions.append(_condition_hard_satisfied(slot, latent))
    elif slot["kind"] == "cadence_turn":
        conditions.append(_condition_hard_satisfied(
            {"kind": "cadence", "op": "gt", "threshold": slot["cadence_threshold"]}, latent))
        conditions.append(latent.get("turn") is True)
    if not conditions:
        return 3
    satisfied = sum(bool(c) for c in conditions)
    ratio = satisfied / len(conditions)
    if ratio >= 1.0:
        return 3
    if ratio >= 0.5:
        return 2
    return 1


def build_dataset(seed: int = DEFAULT_SEED) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    rng = random.Random(seed)
    specs = _scenario_specs()
    clips: list[dict[str, Any]] = []
    latent_truth: list[dict[str, Any]] = []
    query_entries: list[dict[str, Any]] = []
    truth_queries: list[dict[str, Any]] = []
    direction_pairs: list[dict[str, Any]] = []
    challenges: list[dict[str, Any]] = []
    labeled_builders: list[dict[str, Any]] = []

    clip_seq = 0
    for g_index, spec in enumerate(specs):
        stroke = spec["stroke"] or rng.choice(list(STROKE_SEGMENT_BASE.keys()))
        cycle = spec["cycle"] if spec["cycle"] is not None else rng.randint(1, 14)
        group_start_seq = clip_seq
        group_latents: list[dict[str, Any]] = []
        group_raw: list[dict[str, Any]] = []

        # 为该组 4 个片段生成潜真值与观测值
        group_plans: list[dict[str, Any]] = []
        if spec.get("challenge") == "glitch_outlier":
            # C49 (组内第1个): 元数据 50m 离群 41.2，潜真值正常 28.0，仰泳
            group_plans.append(dict(role="glitch_top", stroke="backstroke", cycle=13,
                                    split_override={"50m": (41.2, 28.0)},
                                    cadence=50.5, turn=False,
                                    missing=[]))
            # C50: 真正异常目标，潜/观测 50m ≈ 33.6
            group_plans.append(dict(role="true_target", stroke="backstroke", cycle=13,
                                    split_override={"50m": (33.5, 33.6)},
                                    cadence=49.8, turn=True,
                                    missing=[]))
            # C51 常规同组伙伴
            group_plans.append(dict(role="normal_mate", stroke="backstroke", cycle=13,
                                    split_override=None, cadence=51.2, turn=False,
                                    missing=["cadence"]))
            # C52 部分分段
            group_plans.append(dict(role="partial_mate", stroke="backstroke", cycle=13,
                                    split_mask=["100m"], cadence=None, turn=None,
                                    missing=["cadence", "turn"]))
        elif spec.get("challenge") == "turn_false_positive":
            # C53: 元数据划频 65 / 转身有（双误报），潜真值划频 52 / 无转身
            group_plans.append(dict(role="misleading_top", stroke="butterfly", cycle=14,
                                    cadence_obs=65.0, cadence_latent=52.0,
                                    turn_obs=True, turn_latent=False, missing=[]))
            # C54: 真目标，划频高（观测=潜），转身潜真但元数据缺失
            group_plans.append(dict(role="true_target", stroke="butterfly", cycle=14,
                                    cadence_obs=63.8, cadence_latent=64.2,
                                    turn_obs=None, turn_latent=True, missing=["turn"]))
            # C55 常规
            group_plans.append(dict(role="normal_mate", stroke="butterfly", cycle=14,
                                    cadence_obs=52.4, cadence_latent=52.1,
                                    turn_obs=False, turn_latent=False, missing=[]))
            # C56 缺失载体
            group_plans.append(dict(role="missing_mate", stroke="butterfly", cycle=14,
                                    cadence_obs=None, cadence_latent=55.0,
                                    turn_obs=None, turn_latent=True, missing=["cadence", "turn"]))
        else:
            # 常规 4 角色：A 异常目标 / N 正常配对 / M 缺失载体 / P 部分分段
            tseg = spec.get("segment")
            base_seg = STROKE_SEGMENT_BASE[stroke]
            delta = rng.uniform(*spec["delta_range"]) if "delta_range" in spec else 0.0
            a_split_latent: dict[str, float] = {}
            n_split_latent: dict[str, float] = {}
            a_split_obs: dict[str, float] = {}
            n_split_obs: dict[str, float] = {}

            def normal_seg_value(seg: str) -> float:
                return base_seg[seg] + rng.uniform(-0.35, 0.35)

            if spec["kind"] == "split":
                assert tseg is not None
                n_value = base_seg[tseg] + rng.uniform(-0.25, 0.25)
                if spec["op"] == "gt":
                    a_value = base_seg[tseg] + delta + rng.uniform(-0.2, 0.2)
                elif spec["op"] == "lt":
                    a_value = base_seg[tseg] - delta + rng.uniform(-0.2, 0.2)
                else:  # between：A 落在异常区间带内
                    a_value = base_seg[tseg] + delta + rng.uniform(-0.3, 0.3)
                n_obs = _round1(n_value + rng.uniform(-0.12, 0.12))
                a_obs = _round1(a_value + rng.uniform(-0.12, 0.12))
                n_split_latent[tseg] = _round2(n_value)
                a_split_latent[tseg] = _round2(a_value)
                n_split_obs[tseg] = n_obs
                a_split_obs[tseg] = a_obs
                for seg in ("25m", "50m", "100m"):
                    if seg == tseg:
                        continue
                    v = normal_seg_value(seg)
                    a_split_obs[seg] = _round1(v + rng.uniform(-0.1, 0.1))
                    a_split_latent[seg] = _round2(v)
                    n_split_obs[seg] = _round1(normal_seg_value(seg))
                    n_split_latent[seg] = _round2(n_split_obs[seg])
            else:
                for seg in ("25m", "50m", "100m"):
                    v = normal_seg_value(seg)
                    a_split_obs[seg] = _round1(v)
                    a_split_latent[seg] = _round2(v)
                    n_split_obs[seg] = _round1(normal_seg_value(seg))
                    n_split_latent[seg] = _round2(n_split_obs[seg])

            a_cad_latent = CADENCE_BASE[stroke] + rng.uniform(-2.0, 2.0)
            n_cad_latent = CADENCE_BASE[stroke] + rng.uniform(-2.0, 2.0)
            a_cad_obs = _round1(a_cad_latent + rng.uniform(-0.4, 0.4))
            n_cad_obs = _round1(n_cad_latent + rng.uniform(-0.4, 0.4))
            if spec["kind"] == "cadence":
                a_cad_latent = CADENCE_BASE[stroke] + delta
                a_cad_obs = _round1(a_cad_latent + rng.uniform(-0.5, 0.5))

            # 转身状态：Q11 需要 A/P 有转身、N 无、M 缺失
            if spec["qid"] == "Q11":
                turn_plan = [True, False, None, True]
                turn_latent_plan = [True, False, False, True]
            else:
                turn_plan = [rng.choice([True, False, None]) for _ in range(4)]
                turn_latent_plan = [t if t is not None else rng.choice([True, False]) for t in turn_plan]

            group_plans = [
                dict(role="A_anomaly", stroke=stroke, cycle=cycle,
                      split_obs=a_split_obs, split_latent=a_split_latent,
                      cadence_obs=a_cad_obs, cadence_latent=_round2(a_cad_latent),
                      turn_obs=turn_plan[0], turn_latent=turn_latent_plan[0], missing=[]),
                dict(role="N_normal", stroke=stroke, cycle=cycle,
                      split_obs=n_split_obs, split_latent=n_split_latent,
                      cadence_obs=n_cad_obs, cadence_latent=_round2(n_cad_latent),
                      turn_obs=turn_plan[1], turn_latent=turn_latent_plan[1], missing=[]),
                dict(role="M_missing", stroke=stroke, cycle=cycle,
                      split_obs={k: v for k, v in n_split_obs.items() if rng.random() < 0.8},
                      split_latent=n_split_latent,
                      cadence_obs=None, cadence_latent=_round2(n_cad_latent),
                      turn_obs=turn_plan[2], turn_latent=turn_latent_plan[2],
                      missing=["cadence"] + (["turn"] if turn_plan[2] is None else [])),
                dict(role="P_partial", stroke=stroke, cycle=cycle,
                      split_obs={seg: n_split_obs.get(seg) for seg in
                                 rng.sample(["25m", "50m", "100m"], k=rng.choice([1, 2]))
                                 if n_split_obs.get(seg) is not None},
                      split_latent=n_split_latent,
                      cadence_obs=_round1(n_cad_obs + rng.uniform(-1.5, 1.5)),
                      cadence_latent=_round2(n_cad_latent),
                      turn_obs=turn_plan[3], turn_latent=turn_latent_plan[3],
                      missing=(["turn"] if turn_plan[3] is None else [])),
            ]

        # 阈值与查询文本（常规锚点从 A/N 观测值中点推导，保证真值可核对）
        intended: dict[str, Any] = {"stroke": spec["stroke"], "cycle": spec["cycle"]}
        text = spec["text"]
        thresholds: dict[str, Any] = {}
        if spec.get("challenge") == "glitch_outlier":
            t = spec["fixed_threshold"]
            thresholds = {"t": f"{t:.1f}"}
            intended["timing"] = [{"target": "split", "segment": spec["segment"],
                                   "op": "gt", "threshold": t, "threshold2": None, "unit": "s"}]
        elif spec.get("challenge") == "turn_false_positive":
            t = spec["fixed_cadence_threshold"]
            thresholds = {"t": f"{t:.1f}"}
            intended["timing"] = [{"target": "cadence", "segment": None,
                                   "op": "gt", "threshold": t, "threshold2": None, "unit": "spm"}]
            intended["turn"] = {"wanted": True}
        elif spec["kind"] == "split":
            a_clip_plan = group_plans[0]
            n_clip_plan = group_plans[1]
            a_val = a_clip_plan["split_obs"][spec["segment"]]
            n_val = n_clip_plan["split_obs"][spec["segment"]]
            if spec["op"] == "between":
                width = spec["width"]
                lo = _round1(a_val - width)
                hi = _round1(a_val + width)
                thresholds = {"lo": f"{lo:.1f}", "hi": f"{hi:.1f}"}
                intended["timing"] = [{"target": "split", "segment": spec["segment"],
                                       "op": "between", "threshold": lo, "threshold2": hi, "unit": "s"}]
            else:
                t = _round1((a_val + n_val) / 2.0)
                if spec["op"] == "gt":
                    if not (n_val < t < a_val):
                        t = _round1(n_val + (a_val - n_val) * 0.5)
                else:
                    if not (a_val < t < n_val):
                        t = _round1(a_val + (n_val - a_val) * 0.5)
                thresholds = {"t": f"{t:.1f}"}
                intended["timing"] = [{"target": "split", "segment": spec["segment"],
                                       "op": spec["op"], "threshold": t,
                                       "threshold2": None, "unit": "s"}]
        elif spec["kind"] == "cadence":
            a_val = group_plans[0]["cadence_obs"]
            n_val = group_plans[1]["cadence_obs"]
            t = _round1((a_val + n_val) / 2.0)
            thresholds = {"t": f"{t:.1f}"}
            intended["timing"] = [{"target": "cadence", "segment": None,
                                   "op": "gt", "threshold": t, "threshold2": None, "unit": "spm"}]
        elif spec["kind"] == "turn":
            intended["turn"] = {"wanted": True}

        raw_text = text.format(**thresholds)
        slot_for_grades = dict(intended)

        # 渲染组内 4 条片段
        group_clip_ids: list[str] = []
        for role_index, plan in enumerate(group_plans):
            clip_seq += 1
            cid = f"C{clip_seq:04d}"
            group_clip_ids.append(cid)
            missing_declared = list(plan.get("missing", []))
            if spec.get("challenge") == "glitch_outlier":
                if plan.get("split_override"):
                    split_obs = {seg: pair[0] for seg, pair in plan["split_override"].items()}
                    split_latent = {seg: pair[1] for seg, pair in plan["split_override"].items()}
                else:
                    segs = plan.get("split_mask") or ("25m", "50m", "100m")
                    split_obs = {
                        seg: _round1(STROKE_SEGMENT_BASE["backstroke"][seg] + rng.uniform(-0.3, 0.3))
                        for seg in segs
                    }
                    split_latent = dict(split_obs)
                cadence_obs = plan["cadence"]
                cadence_latent = plan["cadence"]
                turn_obs = plan["turn"]
                turn_latent = plan["turn"]
                if cadence_latent is None:
                    cadence_latent = 50.0
                if turn_latent is None:
                    turn_latent = False
            elif spec.get("challenge") == "turn_false_positive":
                split_obs = {seg: _round1(STROKE_SEGMENT_BASE["butterfly"][seg] + rng.uniform(-0.3, 0.3))
                             for seg in ("25m", "50m", "100m")}
                split_latent = dict(split_obs)
                cadence_obs = plan["cadence_obs"]
                cadence_latent = plan["cadence_latent"]
                turn_obs = plan["turn_obs"]
                turn_latent = plan["turn_latent"]
            else:
                split_obs = dict(plan["split_obs"])
                split_latent = dict(plan["split_latent"])
                cadence_obs = plan["cadence_obs"]
                cadence_latent = plan["cadence_latent"]
                turn_obs = plan["turn_obs"]
                turn_latent = plan["turn_latent"]

            raw_record = _render_raw_clip(
                cid=cid, ordinal=clip_seq - 1, stroke=plan["stroke"], cycle=plan["cycle"],
                split_values=split_obs, cadence=cadence_obs, turn=turn_obs,
                missing_declared=missing_declared, rng=rng,
            )
            clips.append(raw_record)
            latent_truth.append({
                "clip_id": cid,
                "role": plan["role"],
                "stroke": plan["stroke"],
                "cycle": plan["cycle"],
                "splits": {seg: _round2(val) for seg, val in split_latent.items()},
                "cadence": cadence_latent,
                "turn": turn_latent,
                "observed_splits": {seg: _round1(val) for seg, val in split_obs.items()},
                "observed_cadence": cadence_obs,
                "observed_turn": turn_obs,
            })
            group_latents.append(latent_truth[-1])

        # 人工等级在全部片段构造完成后统一计算（见循环后）
        labeled_builders.append({
            "qid": spec["qid"], "raw_text": raw_text, "spec": spec, "intended": intended,
        })
        truth_queries.append({
            "query_id": spec["qid"],
            "raw_text": raw_text,
            "intended_slots": intended,
            "target_clip_id": group_clip_ids[0] if spec["kind"] != "cadence_turn" else group_clip_ids[1],
            "group_clip_ids": group_clip_ids,
            "challenge": spec.get("challenge"),
        })

        # 方向核对配对（常规锚点 A 高方向 vs N 低方向，同泳姿同周期）
        if spec["qid"] in {f"Q{i:02d}" for i in range(1, 13)}:
            a_id, n_id = group_clip_ids[0], group_clip_ids[1]
            pair_id = f"PAIR-{spec['qid']}"
            if spec["kind"] == "split":
                a_val = latent_truth[group_start_seq + 0]["splits"][spec["segment"]]
                n_val = latent_truth[group_start_seq + 1]["splits"][spec["segment"]]
                # positive_clip 指“按查询方向分量应当更高”的片段（异常目标 A）；
                # lt 方向下 A 的原始计时值更低，但相关性分量更高。
                value_direction = "positive_value_higher" if spec["op"] in ("gt", "between") \
                    else "positive_value_lower"
                direction_pairs.append({
                    "pair_id": pair_id, "query_id": spec["qid"], "channel": "split",
                    "subfield": "split", "segment": spec["segment"], "op": spec["op"],
                    "positive_clip_id": a_id, "negative_clip_id": n_id,
                    "positive_value": round(a_val, 2), "negative_value": round(n_val, 2),
                    "value_direction": value_direction,
                    "expected_component_order": "positive_clip_component_gt_negative_clip_component",
                })
            elif spec["kind"] == "cadence":
                a_val = latent_truth[group_start_seq]["cadence"]
                n_val = latent_truth[group_start_seq + 1]["cadence"]
                direction_pairs.append({
                    "pair_id": pair_id, "query_id": spec["qid"], "channel": "cadence_turn",
                    "subfield": "cadence", "segment": None, "op": "gt",
                    "positive_clip_id": a_id, "negative_clip_id": n_id,
                    "positive_value": a_val, "negative_value": n_val,
                    "value_direction": "positive_value_higher",
                    "expected_component_order": "positive_clip_component_gt_negative_clip_component",
                })
            elif spec["kind"] == "turn":
                direction_pairs.append({
                    "pair_id": pair_id, "query_id": spec["qid"], "channel": "cadence_turn",
                    "subfield": "turn", "segment": None, "op": "turn_present",
                    "positive_clip_id": group_clip_ids[0], "negative_clip_id": group_clip_ids[1],
                    "positive_value": True, "negative_value": False,
                    "value_direction": "positive_match_present",
                    "expected_component_order": "positive_clip_component_gt_negative_clip_component",
                })

        if spec.get("challenge"):
            if spec["challenge"] == "glitch_outlier":
                challenges.append({
                    "query_id": spec["qid"], "type": "measurement_outlier",
                    "misleading_rank1_clip_id": group_clip_ids[0],
                    "true_target_clip_id": group_clip_ids[1],
                    "misleading_observed": {"segment": "50m", "value": 41.2},
                    "misleading_latent": {"segment": "50m", "value": 28.0},
                    "true_target_latent": {"segment": "50m", "value": 33.6},
                    "expected_low_confidence": True,
                })
            else:
                challenges.append({
                    "query_id": spec["qid"], "type": "turn_false_positive",
                    "misleading_rank1_clip_id": group_clip_ids[0],
                    "true_target_clip_id": group_clip_ids[1],
                    "misleading_observed": {"cadence": 65.0, "turn": True},
                    "misleading_latent": {"cadence": 52.0, "turn": False},
                    "true_target_observed": {"cadence": 63.8, "turn": None},
                    "true_target_latent": {"cadence": 64.2, "turn": True},
                    "expected_low_confidence": True,
                })

    # 全候选集逐条人工等级（依据潜真值），保证每条标注查询覆盖全部片段
    for builder in labeled_builders:
        grade_slot = _grade_slot_from_intended(builder["intended"])
        labels = {
            lat["clip_id"]: _grade_for(builder["spec"], grade_slot, lat)
            for lat in latent_truth
        }
        query_entries.append({
            "query_id": builder["qid"],
            "raw_text": builder["raw_text"],
            "kind": "labeled",
            "labels": labels,
        })

    # 无标注查询（保留但不计指标）
    query_entries.append({
        "query_id": "Q15",
        "raw_text": "自由泳 第3周期",
        "kind": "unlabeled",
        "labels": None,
    })
    query_entries.append({
        "query_id": "Q16",
        "raw_text": "划频偏低 42 次/分",
        "kind": "unlabeled",
        "labels": None,
    })
    # 边界：空描述 / 无任何槽位 -> E_QUERY
    query_entries.append({"query_id": "QE1", "raw_text": "", "kind": "edge_invalid", "labels": None})
    query_entries.append({
        "query_id": "QE2",
        "raw_text": "帮我把今天的训练视频按日期归档",
        "kind": "edge_invalid",
        "labels": None,
    })

    clips_doc = {
        "dataset": "underwater_training_clips",
        "generator": "swimret.generator",
        "generator_version": GENERATOR_VERSION,
        "seed": seed,
        "clip_count": len(clips),
        "clips": clips,
    }
    queries_doc = {
        "dataset": "coach_search_queries",
        "generator": "swimret.generator",
        "generator_version": GENERATOR_VERSION,
        "seed": seed,
        "query_count": len(query_entries),
        "queries": query_entries,
    }
    truth_doc = {
        "generator_version": GENERATOR_VERSION,
        "seed": seed,
        "stroke_segment_baselines": STROKE_SEGMENT_BASE,
        "cadence_baselines": CADENCE_BASE,
        "clip_truth": latent_truth,
        "queries": truth_queries,
        "direction_pairs": direction_pairs,
        "challenges": challenges,
        "grade_scale": {"0": "不相关", "1": "弱相关/类目命中但异常不成立",
                        "2": "部分相关", "3": "完全命中"},
    }
    return clips_doc, queries_doc, truth_doc


def _grade_slot_from_intended(intended: dict[str, Any]) -> dict[str, Any]:
    """把生成器记录的 intended_slots 转成等级判定函数使用的 slot 形态。"""
    slot: dict[str, Any] = {"kind": "none"}
    timings = intended.get("timing") or []
    if timings:
        timing = timings[0]
        if timing["target"] == "split":
            slot = {"kind": "split", "segment": timing["segment"], "op": timing["op"],
                    "threshold": timing["threshold"], "threshold2": timing.get("threshold2")}
        elif timing["target"] == "cadence":
            if intended.get("turn"):
                slot = {"kind": "cadence_turn", "cadence_threshold": timing["threshold"]}
            else:
                slot = {"kind": "cadence", "op": timing["op"], "threshold": timing["threshold"]}
    elif intended.get("turn"):
        slot = {"kind": "turn"}
    return slot


def write_dataset(data_dir: str | Path, seed: int = DEFAULT_SEED, force: bool = False) -> dict[str, Any]:
    """生成并落盘三份数据文件 + 清单；已存在且非 force 时保持不动并回读哈希。"""
    data_path = Path(data_dir)
    data_path.mkdir(parents=True, exist_ok=True)
    clips_path = data_path / "swim_clips.json"
    queries_path = data_path / "swim_queries.json"
    truth_path = data_path / "ground_truth.json"
    manifest_path = data_path / "generation_manifest.json"

    if clips_path.exists() and queries_path.exists() and truth_path.exists() and not force:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}
        manifest["existing"] = True
        return manifest

    clips_doc, queries_doc, truth_doc = build_dataset(seed)
    clips_bytes = canonical_json_bytes(clips_doc)
    queries_bytes = canonical_json_bytes(queries_doc)
    truth_bytes = canonical_json_bytes(truth_doc)
    clips_path.write_bytes(clips_bytes)
    queries_path.write_bytes(queries_bytes)
    truth_path.write_bytes(truth_bytes)
    manifest = {
        "seed": seed,
        "generator_version": GENERATOR_VERSION,
        "files": {
            "swim_clips.json": {"bytes": len(clips_bytes), "sha256": _sha256_bytes(clips_bytes)},
            "swim_queries.json": {"bytes": len(queries_bytes), "sha256": _sha256_bytes(queries_bytes)},
            "ground_truth.json": {"bytes": len(truth_bytes), "sha256": _sha256_bytes(truth_bytes)},
        },
        "clip_count": clips_doc["clip_count"],
        "query_count": queries_doc["query_count"],
        "direction_pair_count": len(truth_doc["direction_pairs"]),
        "challenge_count": len(truth_doc["challenges"]),
    }
    manifest_path.write_bytes(canonical_json_bytes(manifest))
    return manifest


def load_dataset(data_dir: str | Path) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    data_path = Path(data_dir)
    clips_doc = json.loads((data_path / "swim_clips.json").read_text(encoding="utf-8"))
    queries_doc = json.loads((data_path / "swim_queries.json").read_text(encoding="utf-8"))
    truth_doc = json.loads((data_path / "ground_truth.json").read_text(encoding="utf-8"))
    return clips_doc, queries_doc, truth_doc
