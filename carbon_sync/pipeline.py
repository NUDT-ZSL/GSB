"""端到端编排：加载 → 校验 → 主推演 → 参考机复核 → 比对 → 持久化。"""
from __future__ import annotations

import os
from typing import Any, Dict, Optional

from .compare import compare_run
from .engine import SimulationEngine
from .persist import persist_run, write_json
from .reference import run_reference
from .validate import load_scenario_inputs, validate_model


def run_scenario(input_dir: str, records_root: str = "records",
                scenario_name: Optional[str] = None,
                persist: bool = True) -> Dict[str, Any]:
    nodes_doc, config, events = load_scenario_inputs(input_dir)
    errors, model = validate_model(nodes_doc, config, events)
    name = scenario_name or config.get("scenario") or os.path.basename(
        os.path.normpath(input_dir))
    records_dir = os.path.join(records_root, name)
    os.makedirs(records_dir, exist_ok=True)

    validation_report = {
        "ok": not errors,
        "error_count": len(errors),
        "errors": errors,
        "input_dir": os.path.abspath(input_dir),
        "scenario": name,
    }

    if errors:
        if persist:
            write_json(os.path.join(records_dir, "validation_report.json"),
                       validation_report)
        return {"ok": False, "scenario": name, "errors": errors,
                "validation": validation_report, "records_dir": records_dir}

    result = SimulationEngine(model, config, events, scenario=name).run()
    ref_output = run_reference(input_dir)
    comparison = compare_run(result, ref_output)

    if persist:
        persist_run(records_dir, name, result, comparison, validation_report)

    return {
        "ok": True,
        "scenario": name,
        "validation": validation_report,
        "result": result,
        "reference": ref_output,
        "comparison": comparison,
        "records_dir": records_dir,
    }


def discover_scenario_dirs(inputs_root: str) -> list:
    if not os.path.isdir(inputs_root):
        return []
    found = []
    for name in sorted(os.listdir(inputs_root)):
        path = os.path.join(inputs_root, name)
        if os.path.isdir(path) and os.path.exists(os.path.join(path, "nodes.json")):
            found.append(path)
    return found
