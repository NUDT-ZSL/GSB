"""读取生成器产物或外部 JSON 输入，并转换为内部模型。"""

import json
import os
from typing import Any, Dict, List

from .models import Rule, Sample, StatusPeriod, Trigger


def _load_json(path: str) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def load_dataset(path: str) -> Dict[str, Any]:
    """支持合并数据集文件，或包含拆分 JSON 的目录。"""
    if os.path.isdir(path):
        dataset_path = os.path.join(path, "dataset.json")
        if os.path.exists(dataset_path):
            return _load_json(dataset_path)
        merged: Dict[str, Any] = {}
        for filename in ("signals.json", "status_periods.json", "rules.json",
                         "triggers.json", "truth.json"):
            file_path = os.path.join(path, filename)
            if os.path.exists(file_path):
                merged.update(_load_json(file_path))
        return merged
    return _load_json(path)


def parse_rules(payload: Dict[str, Any]) -> List[Rule]:
    return [
        Rule(item["rule_id"], item["point_id"], item.get("max_triggers"),
             item.get("description", ""))
        for item in payload.get("rules", [])
    ]


def parse_triggers(payload: Dict[str, Any]) -> List[Trigger]:
    return [
        Trigger(item["trigger_id"], item["rule_id"], item["point_id"],
                int(item["start_ts"]), int(item["end_ts"]))
        for item in payload.get("triggers", [])
    ]


def parse_status_periods(payload: Dict[str, Any]) -> List[StatusPeriod]:
    return [
        StatusPeriod(item["label"], int(item["start_ts"]), int(item["end_ts"]))
        for item in payload.get("status_periods", [])
    ]


def parse_signals(payload: Dict[str, Any]) -> Dict[str, List[Sample]]:
    return {
        point_id: [
            Sample(int(item["ts"]),
                   None if item["value"] is None else float(item["value"]))
            for item in samples
        ]
        for point_id, samples in payload.get("signals", {}).items()
    }

