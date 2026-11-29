"""输入目录与策略声明文件的读写（仅标准库 json）。"""

from __future__ import annotations

import json
import os

from .generator import default_policy, generate_scenario
from .model import Policy
from .validation import validate_and_build

SCENARIO_FILES = (
    "aggnodes",
    "gateways",
    "instruments",
    "offered",
    "observed_success",
    "observed_delay",
    "health_gateway",
    "health_agg",
    "events",
)


def write_generated_input(input_dir: str, seed: int):
    os.makedirs(input_dir, exist_ok=True)
    scenario_data = generate_scenario(seed)
    meta = {key: scenario_data[key] for key in ("seed", "horizon")}
    with open(os.path.join(input_dir, "scenario_meta.json"), "w",
              encoding="utf-8") as handle:
        json.dump(meta, handle, ensure_ascii=False, indent=2)
    for name in SCENARIO_FILES:
        with open(os.path.join(input_dir, f"{name}.json"), "w",
                  encoding="utf-8") as handle:
            json.dump(scenario_data[name], handle, ensure_ascii=False, indent=2)
    with open(os.path.join(input_dir, "policy.json"), "w",
              encoding="utf-8") as handle:
        json.dump(default_policy(), handle, ensure_ascii=False, indent=2)
    return scenario_data


def load_scenario(input_dir: str):
    with open(os.path.join(input_dir, "scenario_meta.json"),
              encoding="utf-8") as handle:
        data = json.load(handle)
    for name in SCENARIO_FILES:
        path = os.path.join(input_dir, f"{name}.json")
        with open(path, encoding="utf-8") as handle:
            data[name] = json.load(handle)
    return validate_and_build(data)


def load_policy(path: str) -> Policy:
    with open(path, encoding="utf-8") as handle:
        return Policy.from_dict(json.load(handle))

