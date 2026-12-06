"""Load local JSON fixtures and build lookup indexes."""

from __future__ import annotations
import json
from pathlib import Path
from typing import Any, Dict, List

from .tokenizer import build_lexicon


REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = REPO_ROOT / "data"


def load_json(path: Path | str) -> Any:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def load_resources(data_dir: Path | str = DEFAULT_DATA_DIR) -> dict:
    data_path = Path(data_dir)
    terminology = load_json(data_path / "terminology.json")
    tools = load_json(data_path / "tools.json")
    works = load_json(data_path / "works.json")
    samples_path = data_path / "annotated_samples.json"
    samples = load_json(samples_path) if samples_path.exists() else {"samples": []}
    base_lexicon = load_json(data_path / "lexicon.json")
    lexicon = build_lexicon(base_lexicon, {"terminology": terminology, "tools": tools, "works": works})

    term_by_id: Dict[str, dict] = {}
    form_index: Dict[str, List[dict]] = {}
    sense_index: Dict[str, dict] = {}
    for term in terminology["terms"]:
        term_by_id[term["term_id"]] = term
        for form in term.get("candidate_forms", [term["headword"]]):
            form_index.setdefault(form, []).append(
                {
                    "term_id": term["term_id"],
                    "term": term["headword"],
                    "form": form,
                    "term_data": term,
                }
            )
        for sense in term.get("senses", []):
            sense_index[sense["sense_id"]] = {"term": term, "sense": sense}

    process_by_name = {process["process_name"]: process for process in tools["processes"]}
    process_by_id = {process["process_id"]: process for process in tools["processes"]}

    tool_surface_index: Dict[str, List[dict]] = {}
    for process in tools["processes"]:
        for tool in process.get("tools", []):
            entry = {"tool": tool, "process": process}
            for surface in [tool["name"], *tool.get("aliases", [])]:
                tool_surface_index.setdefault(surface, []).append(entry)

    component_surface_index: Dict[str, List[dict]] = {}
    work_by_id: Dict[str, dict] = {}
    for work in works.get("works", []):
        work_by_id[work["work_id"]] = work
        for component in work.get("components", []):
            entry = {"work": work, "component": component}
            for surface in [component["name"], *component.get("aliases", [])]:
                component_surface_index.setdefault(surface, []).append(entry)

    return {
        "data_dir": data_path,
        "terminology": terminology,
        "tools": tools,
        "works": works,
        "samples": samples,
        "lexicon": lexicon,
        "term_by_id": term_by_id,
        "form_index": form_index,
        "sense_index": sense_index,
        "process_by_name": process_by_name,
        "process_by_id": process_by_id,
        "tool_surface_index": tool_surface_index,
        "component_surface_index": component_surface_index,
        "work_by_id": work_by_id,
    }


def find_record_files(record_dir: Path | str) -> List[Path]:
    root = Path(record_dir)
    if not root.exists():
        raise FileNotFoundError(f"记录目录不存在: {root}")
    return sorted(path for path in root.rglob("*.txt") if path.is_file())
