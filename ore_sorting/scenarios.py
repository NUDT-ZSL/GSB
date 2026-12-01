"""两个人工场景检验。

1. 脉石占比突增：同一模型与阈值下，把脉石占比从基线 25% 提到 65%，
   检验真实脉石是否更多进入废料（脉石）通道。
2. 代价矩阵反转：固定同一个模型概率输出，分别用基线与反转代价矩阵
   搜索阈值，检验阈值搜索方向是否随代价反转而反向调整。
"""

import numpy as np

from . import config
from .errors import E5001_SCENARIO_FAIL, ErrorLog
from .samples import generate_scenario_particles
from .table import build_table_from_rows
from .thresholds import (
    apply_thresholds,
    confusion_matrix,
    expected_cost,
    log_proba,
    search_thresholds,
)


def _rows_to_table(rows):
    numeric = config.FEATURE_COLS + [config.GRADE_COL, config.LABEL_COL]
    return build_table_from_rows(config.REQUIRED_COLS, rows, numeric)


def gangue_surge_test(encoder, selector, model, deltas, cost_matrix, error_log):
    base_rows, base_y = generate_scenario_particles(
        config.BASE_GANGUE_RATIO, config.SURGE_N, config.SEED + 101
    )
    surge_rows, surge_y = generate_scenario_particles(
        config.SURGE_GANGUE_RATIO, config.SURGE_N, config.SEED + 102
    )

    def encode_predict(rows):
        table = _rows_to_table(rows)
        enc = encoder.transform(table)
        selector.add_columns(enc)
        x = enc.matrix(encoder.feature_cols + selector.selected)
        pred = apply_thresholds(log_proba(model, x), deltas)
        return x, np.asarray([r[config.LABEL_COL] for r in rows]), pred

    _, base_true, base_pred = encode_predict(base_rows)
    _, surge_true, surge_pred = encode_predict(surge_rows)

    gangue = config.CLASSES.index("gangue")

    def gangue_to_waste_rate(true, pred):
        mask = true == gangue
        return float((pred[mask] == gangue).mean())

    base_rate = gangue_to_waste_rate(base_true, base_pred)
    surge_rate = gangue_to_waste_rate(surge_true, surge_pred)

    base_cm = confusion_matrix(base_true, base_pred)
    surge_cm = confusion_matrix(surge_true, surge_pred)
    base_cost = expected_cost(base_true, base_pred, cost_matrix)
    surge_cost = expected_cost(surge_true, surge_pred, cost_matrix)

    # 业务判据有两条：
    # 1) 单位质量判据——脉石进入废料通道的比例不允许出现实质性下降，
    #    允许 2 个百分点容差吸收人工样本的随机抖动；
    # 2) 总量判据——脉石占比突增后，被实际送入废料通道的脉石绝对
    #    数量必须明显增加（这正是“更多脉石进废料通道”的直观含义）。
    rate_ok = surge_rate + 0.02 >= base_rate
    base_gangue_n = int((base_true == gangue).sum())
    surge_gangue_n = int((surge_true == gangue).sum())
    base_mis = int(base_cm[gangue, 0] + base_cm[gangue, 1])
    surge_mis = int(surge_cm[gangue, 0] + surge_cm[gangue, 1])
    base_mis_per_1000 = base_mis / base_gangue_n * 1000.0
    surge_mis_per_1000 = surge_mis / surge_gangue_n * 1000.0
    base_routed_waste = int(base_cm[gangue, gangue])
    surge_routed_waste = int(surge_cm[gangue, gangue])
    volume_ok = surge_routed_waste > base_routed_waste
    passed = bool(rate_ok and volume_ok)
    if not passed:
        error_log.add(
            E5001_SCENARIO_FAIL,
            "scenario_surge",
            f"脉石突增后废料通道比例 {surge_rate:.4f} 显著低于基线 {base_rate:.4f}，"
            f"或废料通道脉石数量 {surge_routed_waste} 未超过基线 {base_routed_waste}",
        )
    return {
        "name": "gangue_surge",
        "base_gangue_ratio": config.BASE_GANGUE_RATIO,
        "surge_gangue_ratio": config.SURGE_GANGUE_RATIO,
        "gangue_to_waste_rate_base": base_rate,
        "gangue_to_waste_rate_surge": surge_rate,
        "gangue_misclass_per_1000_base": base_mis_per_1000,
        "gangue_misclass_per_1000_surge": surge_mis_per_1000,
        "gangue_routed_to_waste_base": base_routed_waste,
        "gangue_routed_to_waste_surge": surge_routed_waste,
        "total_cost_base": base_cost,
        "total_cost_surge": surge_cost,
        "mean_cost_base": base_cost / len(base_true),
        "mean_cost_surge": surge_cost / len(surge_true),
        "confusion_base": base_cm.tolist(),
        "confusion_surge": surge_cm.tolist(),
        "rate_ok": bool(rate_ok),
        "volume_ok": bool(volume_ok),
        "passed": bool(passed),
    }


def cost_reversal_test(x_eval, y_eval, model, base_cost, reversed_cost,
                       error_log):
    base_result, _, _ = search_thresholds(model, x_eval, y_eval, base_cost)
    rev_result, _, _ = search_thresholds(model, x_eval, y_eval, reversed_cost)

    base_deltas = np.array(base_result["threshold_deltas"])
    rev_deltas = np.array(rev_result["threshold_deltas"])
    log_prob = log_proba(model, x_eval)

    # 用两套阈值分别在两套代价下核算，比较调整前后代价
    base_pred = apply_thresholds(log_prob, base_deltas)
    rev_pred = apply_thresholds(log_prob, rev_deltas)
    compare = {
        "base_threshold_under_base_cost": expected_cost(y_eval, base_pred, base_cost),
        "reversed_threshold_under_base_cost": expected_cost(y_eval, rev_pred, base_cost),
        "base_threshold_under_reversed_cost": expected_cost(y_eval, base_pred, reversed_cost),
        "reversed_threshold_under_reversed_cost": expected_cost(y_eval, rev_pred, reversed_cost),
    }

    concentrate = config.CLASSES.index("concentrate")
    gangue = config.CLASSES.index("gangue")
    # 反转后：精矿流失更贵 -> 精矿阈值应上升（更保守，减少精矿被判走）；
    # 脉石混入变便宜 -> 脉石阈值应下降（更宽容，允许更多脉石进入）。
    # delta 越大该类越难被判到，因此期望 rev_d 相对 base_d：
    # 精矿上移、脉石下移。
    direction_ok = (
        rev_deltas[concentrate] >= base_deltas[concentrate] - 1e-9
        and rev_deltas[gangue] <= base_deltas[gangue] + 1e-9
    )
    optimum_ok = (
        compare["reversed_threshold_under_reversed_cost"]
        <= compare["base_threshold_under_reversed_cost"] + 1e-9
    )
    passed = bool(direction_ok and optimum_ok)
    if not passed:
        error_log.add(
            E5001_SCENARIO_FAIL,
            "scenario_reversal",
            f"代价反转阈值方向或最优性不成立 direction_ok={direction_ok} optimum_ok={optimum_ok}",
        )
    return {
        "name": "cost_reversal",
        "base_cost_matrix": base_cost.tolist(),
        "reversed_cost_matrix": reversed_cost.tolist(),
        "base_deltas": base_deltas.tolist(),
        "reversed_deltas": rev_deltas.tolist(),
        "delta_shift": (rev_deltas - base_deltas).tolist(),
        "cost_comparison": compare,
        "direction_ok": bool(direction_ok),
        "optimum_ok": bool(optimum_ok),
        "passed": passed,
    }
