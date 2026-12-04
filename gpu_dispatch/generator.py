"""Fixed-seed sample generator.

The generator materializes all inputs under the working directory.  It never
uses the network.  ``random.Random(seed)`` drives optional filler records; the
acceptance anchors are explicit so boundary behavior is reproducible and easy
to audit.
"""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

from .config import DEFAULT_SEED, SCENARIO_ROOT, catalog_for_seed


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )


def _request(
    request_id: str,
    model_type: str,
    arrival: int,
    compute: int,
    deadline: int,
    *,
    preemptible: bool | None = None,
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "request_id": request_id,
        "model_type": model_type,
        "arrival": arrival,
        "compute": compute,
        "deadline": deadline,
    }
    if preemptible is not None:
        record["preemptible"] = preemptible
    return record


def build_deadline_cluster() -> dict[str, Any]:
    """Concentrated deadlines plus one long low-slack? low-priority job."""
    catalog = catalog_for_seed()
    instances = [
        {
            "instance_id": "DC-A",
            "memory_capacity": 32,
            "compute_capacity": 2,
            "resident_versions": ["MV-3.2"],
            "role": "deadline-cluster GPU A",
        },
        {
            "instance_id": "DC-B",
            "memory_capacity": 32,
            "compute_capacity": 2,
            "resident_versions": ["MV-3.2"],
            "role": "deadline-cluster GPU B",
        },
    ]
    requests = [
        _request("DC-LONG", "vision_material", 0, 6, 30, preemptible=True),
        *[
            _request(f"DC-U{index:02d}", "vision_material", 2, 2, 6)
            for index in range(1, 7)
        ],
    ]
    truth = {
        "scenario": "deadline_cluster",
        "rule": "slack=(deadline-arrival-compute); smaller slack has higher arbitration priority",
        "expected_completions": {
            "DC-U01": 4,
            "DC-U02": 4,
            "DC-U03": 4,
            "DC-U04": 4,
            "DC-U05": 6,
            "DC-U06": 6,
            "DC-LONG": 8,
        },
        "expected_violations": [],
        "expected_preemptions": [
            {
                "request_id": "DC-LONG",
                "preemptor_id": "DC-U04",
                "instance_id": "DC-A",
                "at_round": 2,
                "remaining_amount": 4,
            }
        ],
        "expected_recoveries": [
            {
                "request_id": "DC-LONG",
                "recovery_round": 4,
                "instance_id": "DC-A",
                "wait_before_recovery": 2,
                "slack_at_recovery": 22,
                "delay_candidate": False,
            }
        ],
        "conservation": {"all_request_work_balanced": True},
    }
    return {
        "name": "deadline_cluster",
        "seed": DEFAULT_SEED,
        "catalog": catalog,
        "instances": instances,
        "requests": requests,
        "truth": truth,
    }


def build_memory_shortage() -> dict[str, Any]:
    """A request is exactly one GB above the only version-compatible card."""
    catalog = catalog_for_seed()
    instances = [
        {
            "instance_id": "MEM-GPU-1",
            "memory_capacity": 15,
            "compute_capacity": 4,
            "resident_versions": ["MV-3.2"],
            "role": "memory boundary vision card",
        },
        {
            "instance_id": "MEM-GPU-2",
            "memory_capacity": 32,
            "compute_capacity": 4,
            "resident_versions": ["TD-2.1"],
            "role": "text-only card",
        },
    ]
    requests = [
        _request("MEM-EXACT", "vision_material", 0, 7, 20),
        _request("MEM-BAD", "vision_material", 0, 8, 20),
        _request("MEM-TEXT-OK", "text_document", 0, 5, 12),
    ]
    truth = {
        "scenario": "memory_shortage",
        "expected_completions": {
            "MEM-EXACT": 7,
            "MEM-TEXT-OK": 5,
            "MEM-BAD": None,
        },
        "expected_no_fit": [
            {
                "request_id": "MEM-BAD",
                "category": "MEMORY_SHORTAGE",
                "evidence_code": "ALL_VERSION_COMPATIBLE_INSTANCES_MEMORY_INSUFFICIENT",
                "required_memory": 16,
                "largest_compatible_memory": 15,
            }
        ],
        "expected_violations": [
            {"request_id": "MEM-BAD", "category": "MEMORY_SHORTAGE"}
        ],
        "boundary_checks": [
            {"request_id": "MEM-EXACT", "required_memory": 14, "capacity": 15, "fits": True},
            {"request_id": "MEM-BAD", "required_memory": 16, "capacity": 15, "fits": False},
        ],
    }
    return {
        "name": "memory_shortage",
        "seed": DEFAULT_SEED,
        "catalog": catalog,
        "instances": instances,
        "requests": requests,
        "truth": truth,
    }


def build_preempt_no_recovery() -> dict[str, Any]:
    """Victim is displaced by an urgent job and cannot immediately recover."""
    catalog = catalog_for_seed()
    instances = [
        {
            "instance_id": "PRE-GPU",
            "memory_capacity": 32,
            "compute_capacity": 1,
            "resident_versions": ["MV-3.2"],
            "role": "single-slot vision GPU",
        },
        {
            "instance_id": "PRE-BACKUP",
            "memory_capacity": 32,
            "compute_capacity": 1,
            "resident_versions": ["TD-2.1"],
            "role": "text-only backup cannot host vision model",
        },
    ]
    requests = [
        _request("PRE-V01", "vision_material", 0, 10, 12, preemptible=True),
        _request("PRE-H01", "vision_material", 4, 4, 8, preemptible=True),
    ]
    truth = {
        "scenario": "preempt_no_recovery",
        "expected_completions": {"PRE-H01": 8, "PRE-V01": 14},
        "expected_violations": [
            {
                "request_id": "PRE-V01",
                "category": "PREEMPTION_DELAY",
                "overdue_amount": 2,
                "evidence": {"recovery_round": 8, "slack_at_recovery": -2},
            }
        ],
        "expected_preemptions": [
            {
                "request_id": "PRE-V01",
                "preemptor_id": "PRE-H01",
                "instance_id": "PRE-GPU",
                "at_round": 4,
                "remaining_amount": 6,
            }
        ],
        "expected_recoveries": [
            {
                "request_id": "PRE-V01",
                "recovery_round": 8,
                "instance_id": "PRE-GPU",
                "wait_before_recovery": 4,
                "slack_at_recovery": -2,
                "delay_candidate": True,
            }
        ],
        "conservation": {"preempted_remaining_carried": 6, "request_work_balanced": True},
    }
    return {
        "name": "preempt_no_recovery",
        "seed": DEFAULT_SEED,
        "catalog": catalog,
        "instances": instances,
        "requests": requests,
        "truth": truth,
    }


def build_arbitration_tie() -> dict[str, Any]:
    """Equal slack/priority ties are resolved by deadline then request ID."""
    catalog = catalog_for_seed()
    instances = [
        {
            "instance_id": "TIE-GPU",
            "memory_capacity": 64,
            "compute_capacity": 1,
            "resident_versions": ["MV-3.2"],
        }
    ]
    requests = [
        # slack = 10 - 0 - 4 = 6 for both; deadlines differ.
        _request("TIE-B", "vision_material", 0, 4, 10),
        _request("TIE-A", "vision_material", 0, 4, 11),
    ]
    truth = {
        "scenario": "arbitration_tie",
        "slack_order": ["TIE-B", "TIE-A"],
        "expected_completions": {"TIE-B": 4, "TIE-A": 8},
        "expected_violations": [],
    }
    return {
        "name": "arbitration_tie",
        "seed": DEFAULT_SEED,
        "catalog": catalog,
        "instances": instances,
        "requests": requests,
        "truth": truth,
    }


def build_scenarios() -> list[dict[str, Any]]:
    return [
        build_deadline_cluster(),
        build_memory_shortage(),
        build_preempt_no_recovery(),
        build_arbitration_tie(),
    ]


def build_main_bundle(seed: int = DEFAULT_SEED) -> dict[str, Any]:
    """Build the broad repeatable sample with duplicates and bad records."""
    rng = random.Random(seed)
    catalog = catalog_for_seed()
    instances = [
        {"instance_id": "GPU-A1", "memory_capacity": 48, "compute_capacity": 4, "resident_versions": ["MV-3.2", "TD-2.1"]},
        {"instance_id": "GPU-A2", "memory_capacity": 32, "compute_capacity": 2, "resident_versions": ["MV-3.2"]},
        {"instance_id": "GPU-B1", "memory_capacity": 64, "compute_capacity": 4, "resident_versions": ["TD-2.1", "MM-1.7"]},
        {"instance_id": "GPU-B2", "memory_capacity": 24, "compute_capacity": 2, "resident_versions": ["TD-2.1"]},
        {"instance_id": "GPU-V3", "memory_capacity": 24, "compute_capacity": 1, "resident_versions": ["MV-3.2"]},
        {"instance_id": "GPU-TINY", "memory_capacity": 12, "compute_capacity": 1, "resident_versions": ["TD-2.1"]},
        {"instance_id": "GPU-EV-1", "memory_capacity": 16, "compute_capacity": 1, "resident_versions": ["EV-1.0"]},
    ]

    requests: list[dict[str, Any]] = [
        _request("MAIN-DUP-01", "vision_material", 12, 4, 30),
        _request("MAIN-DUP-01", "vision_material", 8, 4, 25),
        _request("MAIN-BAD-UNKNOWN", "laser_spectrum", 1, 3, 20),
        _request("MAIN-BAD-COMPUTE", "vision_material", 1, 0, 20),
        _request("MAIN-BAD-DEADLINE", "text_document", 10, 2, 5),
        # Known model family but no instance declares TH-1.0.
        _request("MAIN-NO-INSTANCE", "thermal_imaging", 2, 4, 40),
        # 30 * coefficient 2 = 60 GB; every MV card is smaller.
        _request("MAIN-MEM-TOO-BIG", "vision_material", 3, 30, 120),
        # Explicit non-preemptible multimodal critical job.
        _request("MAIN-CRITICAL-MM", "multimodal_inspect", 0, 6, 40, preemptible=False),
        # Exclusive EV version makes this a deterministic preemption/recovery
        # anchor inside the broad fixed-seed sample.
        _request("MAIN-EV-V01", "edge_inspect", 0, 10, 12, preemptible=True),
        _request("MAIN-EV-H01", "edge_inspect", 4, 4, 8, preemptible=True),
        _request("MAIN-CLUSTER-01", "vision_material", 20, 2, 25),
        _request("MAIN-CLUSTER-02", "vision_material", 20, 2, 25),
        _request("MAIN-CLUSTER-03", "text_document", 20, 3, 26),
        _request("MAIN-CLUSTER-04", "text_document", 20, 3, 26),
    ]

    model_choices = [
        "vision_material",
        "vision_material",
        "text_document",
        "text_document",
        "multimodal_inspect",
    ]
    arrival_choices = [0, 1, 2, 3, 5, 6, 8, 10, 12, 14, 16, 18, 22, 24, 28, 32, 36]
    for index in range(1, 29):
        model_type = rng.choice(model_choices)
        arrival = rng.choice(arrival_choices) + rng.randint(0, 2)
        compute = rng.randint(1, 8)
        tight = rng.random() < 0.35
        slack = rng.randint(0, 5) if tight else rng.randint(6, 20)
        deadline = arrival + compute + slack
        record = _request(
            f"MAIN-R{index:03d}",
            model_type,
            arrival,
            compute,
            deadline,
        )
        if model_type == "multimodal_inspect" and rng.random() < 0.35:
            record["preemptible"] = False
        requests.append(record)

    truth = {
        "dataset": "main_fixed_seed",
        "seed": seed,
        "rng_backend": "random.Random",
        "rng_config": {"seed": seed, "filler_records": 28},
        "input_truth": {
            "merge_rule": "earliest arrival and tightest deadline by request_id",
            "slack_formula": "deadline - arrival - compute",
            "memory_formula": "model_memory_coefficient * compute",
        },
        "anchor_requests": {
            "MAIN-DUP-01": {"merged_arrival": 8, "merged_deadline": 25, "slack": 13},
            "MAIN-BAD-UNKNOWN": "E_REQ",
            "MAIN-BAD-COMPUTE": "E_REQ",
            "MAIN-BAD-DEADLINE": "E_REQ",
            "MAIN-NO-INSTANCE": "E_NOFIT/INSTANCE_SHORTAGE",
            "MAIN-MEM-TOO-BIG": "E_NOFIT/MEMORY_SHORTAGE",
            "MAIN-EV-V01": "preempted at round 4 with remaining 6; recovery slack -2",
            "MAIN-EV-H01": "preemptor completes at round 8",
        },
        "invariants": [
            "all committed round resumes reproduce full-run completions",
            "instance compute and memory curves never exceed capacities",
            "request work sum across assignment segments equals compute",
        ],
    }
    return {
        "name": f"main_seed_{seed}",
        "seed": seed,
        "catalog": catalog,
        "instances": instances,
        "requests": requests,
        "truth": truth,
    }


def materialize_dataset(output_root: Path | str = SCENARIO_ROOT.parent, seed: int = DEFAULT_SEED) -> dict[str, Path]:
    """Write the main sample and all acceptance scenarios to disk."""
    root = Path(output_root)
    sample_dir = root / "samples" / f"seed_{seed}"
    scenario_root = root / "scenarios"

    main_bundle = build_main_bundle(seed)
    write_json(sample_dir / "generator_config.json", main_bundle["truth"])
    write_json(sample_dir / "model_catalog.json", main_bundle["catalog"])
    write_json(sample_dir / "instances.json", main_bundle["instances"])
    write_json(sample_dir / "requests_raw.json", main_bundle["requests"])
    write_json(sample_dir / "truth.json", main_bundle["truth"])

    scenario_paths: dict[str, Path] = {}
    for scenario in build_scenarios():
        scenario_dir = scenario_root / scenario["name"]
        write_json(scenario_dir / "generator_config.json", {"seed": scenario["seed"], "scenario": scenario["name"]})
        write_json(scenario_dir / "model_catalog.json", scenario["catalog"])
        write_json(scenario_dir / "instances.json", scenario["instances"])
        write_json(scenario_dir / "requests_raw.json", scenario["requests"])
        write_json(scenario_dir / "truth.json", scenario["truth"])
        scenario_paths[scenario["name"]] = scenario_dir

    manifest = {
        "seed": seed,
        "main_sample": str(sample_dir),
        "scenarios": {name: str(path) for name, path in scenario_paths.items()},
        "offline": True,
    }
    write_json(root / "manifest.json", manifest)
    return {"main": sample_dir, **scenario_paths}
