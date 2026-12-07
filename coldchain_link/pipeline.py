from __future__ import annotations

import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any

from .advice import build_advice
from .common import D, read_json
from .generator import DEFAULT_SEED, generate_samples
from .kernel import run_shaping
from .loader import load_inputs
from .reporting import write_run_outputs
from .storage import save_run


def execute_pipeline(
    input_dir: str | Path,
    output_dir: str | Path | None = None,
    db_path: str | Path | None = None,
    run_id: str | None = None,
    created_at: str | None = None,
    write_files: bool = True,
) -> dict[str, Any]:
    input_path = Path(input_dir)
    bundle = load_inputs(input_path)
    config_doc = read_json(input_path / "link_config.json")
    end_value = config_doc.get("simulation_end_at", "50.000")
    seed = config_doc.get("seed", DEFAULT_SEED)

    resolved_run_id = run_id or f"RUN-{uuid.uuid4().hex[:12]}"
    result = run_shaping(bundle, simulation_end=D(end_value), run_id=resolved_run_id)
    result["seed"] = seed
    advice = build_advice(bundle, result)

    output_paths: dict[str, str] = {}
    if write_files and output_dir is not None:
        output_paths = write_run_outputs(output_dir, bundle, result, advice)

    saved_run_id: str | None = None
    if db_path is not None:
        saved_run_id = save_run(
            db_path,
            bundle,
            result,
            advice=advice,
            run_id=resolved_run_id,
            created_at=created_at,
        )

    return {
        "bundle": bundle,
        "result": result,
        "advice": advice,
        "run_id": saved_run_id or resolved_run_id,
        "output_paths": output_paths,
    }


def ensure_sample_samples(output_dir: str | Path, seed: int = DEFAULT_SEED) -> dict[str, Path]:
    return generate_samples(output_dir, seed=seed)
