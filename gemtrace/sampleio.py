"""Loading of the generated sample bundle."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .geom import Mesh, load_mesh, mesh_from_dict


def load_json(path: str | Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_inputs(data_dir: str | Path) -> dict[str, Any]:
    data = Path(data_dir)
    params = load_json(data / "params.json")
    gem = load_mesh(data / "gem_mesh.json")
    setting = load_json(data / "setting.json")
    materials = load_json(data / "materials.json")
    scene = load_json(data / "scene.json")
    truth_path = data / "truth.json"
    truth = load_json(truth_path) if truth_path.exists() else None
    fixtures = {}
    for fp in sorted(data.glob("gap_fixture_w*.json")):
        fixtures[fp.stem] = load_json(fp)
    fixture_truth_path = data / "gap_fixture_truth.json"
    fixture_truth = load_json(fixture_truth_path) if fixture_truth_path.exists() else None
    return {
        "data_dir": data, "params": params, "gem": gem, "setting": setting,
        "materials": materials, "scene": scene, "truth": truth,
        "fixtures": fixtures, "fixture_truth": fixture_truth,
    }
