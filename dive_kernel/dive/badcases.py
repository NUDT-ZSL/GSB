"""确定性异常输入样例（全部在任何状态提交之前被拒绝）。"""

import copy

from .generator import DeterministicGenerator
from .serializers import serialize_v1


def build_bad_cases(seed=42):
    specs = DeterministicGenerator(seed=seed).generate()
    base = serialize_v1(specs)
    cases = {}

    unknown_version = copy.deepcopy(base)
    unknown_version["schema_version"] = "9.9"
    cases["unknown_version"] = unknown_version

    bad_unit = copy.deepcopy(base)
    bad_unit["schema_version"] = "3.0"
    bad_unit["records"][0]["time-unit"] = "nanosecond"
    cases["unknown_unit"] = bad_unit

    bad_ratio = copy.deepcopy(base)
    bad_ratio["records"][0]["hop_ratios"] = [0.6, 0.3, 0.2]
    cases["ratio_sum"] = bad_ratio

    regression = copy.deepcopy(base)
    first_events = regression["records"][0]["events"]
    first_events[1]["logical_time"] = first_events[0]["logical_time"] - 1000
    cases["time_regression"] = regression
    return cases
