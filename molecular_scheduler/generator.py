from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

DEFAULT_SEED = 20261208
SCENARIO_NAME = "molecular-screening-heterogeneous"


def _node_declarations(rng: random.Random) -> list[dict[str, Any]]:
    cpu_style = rng.randrange(3)
    memory_style = rng.randrange(3)
    cpu_alpha = [16, "16 cores", "16核"][cpu_style]
    memory_alpha = ["64GB", "65536MB", "64 GiB"][memory_style]
    storage_alpha = ["500GB", "512000MB", "0.5TB"][rng.randrange(3)]
    return [
        {
            "node_id": "NODE-CPU-ALPHA",
            "name": "CPU 密集计算节点 A",
            "cpu": cpu_alpha,
            "memory": memory_alpha,
            "local_storage": storage_alpha,
            "tags": ["cpu", "dense", "unit-variants"],
        },
        {
            "node_id": "NODE-CPU-BETA",
            "name": "CPU 批量打分节点 B",
            "cpu_cores": 16,
            "mem": "64GB",
            "scratch_gb": 500,
            "tags": ["cpu", "batch-scoring"],
        },
        {
            "node_id": "NODE-CPU-DELTA",
            "name": "轻量 CPU 事件样本节点",
            "cpu_cores": 8,
            "memory_mb": 32768,
            "local_storage_gb": 200,
            "tags": ["cpu", "event-sample"],
        },
        {
            "node_id": "NODE-MEM-GAMMA",
            "name": "大内存性质预测节点",
            "cpu": "64核",
            "memory": "256 GB",
            "local_scratch": "4TB",
            "tags": ["large-memory", "big-molecule"],
        },
        {
            "node_id": "NODE-GPU-A100",
            "name": "A100 GPU 训练节点",
            "cpu_cores": 32,
            "memory": "512GB",
            "local_storage": "2TB",
            "gpus": [
                {"gpu_id": "GPU-A100-0", "model": "NVIDIA A100", "memory": "80GB"},
                {"gpu_id": "GPU-A100-1", "model": "NVIDIA A100", "memory": "80GB"},
            ],
            "tags": ["gpu", "a100"],
        },
        {
            "node_id": "NODE-GPU-RTX-A",
            "name": "RTX3090 候选打分节点 A（故障样本）",
            "cpu": 16,
            "memory": "128GB",
            "storage": "1TB",
            "gpu_models": [{"model": "NVIDIA GeForce RTX 3090", "count": 2, "memory": "24GB"}],
            "tags": ["gpu", "rtx3090", "node-failure-sample"],
        },
        {
            "node_id": "NODE-GPU-RTX-B",
            "name": "RTX3090 候选打分节点 B（备用）",
            "cpu_cores": 16,
            "memory_gb": 128,
            "storage_gb": 1024,
            "gpu_models": [{"model": "RTX 3090", "count": 2, "memory_mb": 24576}],
            "tags": ["gpu", "rtx3090", "failover-target"],
        },
        {
            "node_id": "NODE-GPU-L4",
            "name": "L4 推理节点",
            "cpu_cores": 16,
            "memory": "128GB",
            "local_storage": "1TB",
            "gpu": {"model": "NVIDIA L4", "count": 2, "memory": "24GB"},
            "tags": ["gpu", "l4", "inference"],
        },
        {
            "node_id": "NODE-ERR-BAD",
            "name": "故意声明错误的节点样本",
            "cpu": "not-a-cpu",
            "memory": "64GB",
            "local_storage": "500GB",
            "tags": ["validation-negative-sample"],
        },
    ]


def _anchor_jobs(batch_id: str) -> list[dict[str, Any]]:
    return [
        {
            "job_id": "J-BIGMEM-CANDIDATE-001",
            "name": "大内存候选化合物多性质预测",
            "batch_id": batch_id,
            "molecule_file": "structures/candidate_library/big_molecules_20261208.sdf",
            "label_file": "labels/property_annotations/property_batch_20261208.csv",
            "experiment_batch": "EXP-BIGMEM-01",
            "arrival_time": 0,
            "priority": 85,
            "cpu_cores": 64,
            "memory": "256GB",
            "local_storage": "4TB",
            "duration": "1800s",
            "max_retries": 1,
            "failure_count": 0,
            "tags": ["big-memory", "candidate-scoring", "acceptance-anchor"],
        },
        {
            "job_id": "J-ALPHA-BLOCK-001",
            "name": "Alpha 节点长批量作业",
            "batch_id": batch_id,
            "molecule_file": "structures/batch/alpha_long.sdf",
            "label_file": "labels/batch/alpha_long.csv",
            "experiment_batch": "EXP-ALPHA-LONG",
            "arrival_time": 0,
            "priority": 90,
            "cpu": "16 cores",
            "memory": "64GB",
            "local_storage": "100GB",
            "duration": 1500,
            "max_retries": 0,
            "failure_count": 0,
            "tags": ["capacity-anchor"],
        },
        {
            "job_id": "J-PREEMPT-VICTIM-001",
            "name": "事件指定的高规格长批抢占受害者",
            "batch_id": batch_id,
            "molecule_file": "structures/batch/beta_low_priority.sdf",
            "label_file": "labels/batch/beta_low_priority.csv",
            "experiment_batch": "EXP-LOW-BATCH",
            "arrival_time": 0,
            "priority": 95,
            "cpu_cores": 16,
            "memory": "64GB",
            "local_storage": "100GB",
            "duration": 1800,
            "max_retries": 0,
            "failure_count": 0,
            "tags": ["preemption-victim", "explicit-event-hint", "large-resource-anchor"],
        },
        {
            "job_id": "J-GPU-A100-TRAIN-001",
            "name": "A100 分子表示训练作业",
            "batch_id": batch_id,
            "molecule_file": "structures/training/a100_library.sdf",
            "label_file": "labels/training/a100_labels.csv",
            "experiment_batch": "EXP-GPU-A100",
            "arrival_time": 0,
            "priority": 70,
            "cpu_cores": 32,
            "memory": "512GB",
            "local_storage": "2TB",
            "gpu_count": 2,
            "gpu_model": "NVIDIA A100",
            "gpu_memory": "80GB",
            "duration": 1800,
            "max_retries": 1,
            "failure_count": 0,
            "tags": ["gpu", "a100", "capacity-anchor"],
        },
        {
            "job_id": "J-GPU-RTX-A-FAIL-001",
            "name": "RTX-A 节点故障受影响打分作业",
            "batch_id": batch_id,
            "molecule_file": "structures/candidate/rtx_failure_case.sdf",
            "label_file": "labels/candidate/rtx_failure.csv",
            "experiment_batch": "EXP-RTX-FAILOVER",
            "arrival_time": 0,
            "priority": 60,
            "cpu_cores": 16,
            "memory": "128GB",
            "storage": "1TB",
            "gpu_count": 2,
            "gpu_models": ["RTX 3090"],
            "gpu_memory": "24GB",
            "duration": 900,
            "max_retries": 1,
            "failure_count": 0,
            "tags": ["node-failure-anchor", "rtx3090", "reschedule-check"],
        },
        {
            "job_id": "J-GPU-RTX-B-FILL-001",
            "name": "RTX-B 常驻 GPU 打分作业",
            "batch_id": batch_id,
            "molecule_file": "structures/batch/rtx_b_fill.sdf",
            "label_file": "labels/batch/rtx_b_fill.csv",
            "experiment_batch": "EXP-RTX-B",
            "arrival_time": 0,
            "priority": 55,
            "cpu_cores": 16,
            "memory": "128GB",
            "storage": "1TB",
            "gpu_count": 2,
            "gpu_model": "RTX 3090",
            "gpu_memory_mb": 24576,
            "duration": 1800,
            "max_retries": 0,
            "failure_count": 0,
            "tags": ["gpu", "rtx3090", "capacity-anchor"],
        },
        {
            "job_id": "J-GPU-L4-FILL-001",
            "name": "L4 推理容量锚点作业",
            "batch_id": batch_id,
            "molecule_file": "structures/inference/l4_fill.sdf",
            "label_file": "labels/inference/l4_fill.csv",
            "experiment_batch": "EXP-L4",
            "arrival_time": 0,
            "priority": 50,
            "cpu_cores": 16,
            "memory": "128GB",
            "local_storage": "1TB",
            "gpu_count": 2,
            "gpu_model": "NVIDIA L4",
            "gpu_memory": "24GB",
            "duration": 1800,
            "max_retries": 0,
            "failure_count": 0,
            "tags": ["gpu", "l4", "capacity-anchor"],
        },
        {
            "job_id": "J-CAND-JUMP-001",
            "name": "高峰候选化合物优先打分插队作业",
            "batch_id": batch_id,
            "molecule_file": "structures/candidate/high_priority_candidates.sdf",
            "label_file": "labels/candidate/high_priority_scores.csv",
            "experiment_batch": "EXP-CAND-JUMP",
            "arrival_time": 0,
            "priority": 30,
            "cpu_cores": 8,
            "memory": "32GB",
            "local_storage": "50GB",
            "duration": 600,
            "max_retries": 0,
            "failure_count": 0,
            "tags": ["preemption-target", "candidate-compound-scoring", "acceptance-anchor"],
        },
        {
            "job_id": "J-EVENT-FAIL-001",
            "name": "事件样本注入失败的小作业",
            "batch_id": batch_id,
            "molecule_file": "structures/event/event_failure.sdf",
            "label_file": "labels/event/event_failure.csv",
            "experiment_batch": "EXP-EVENT-FAIL",
            "arrival_time": 0,
            "priority": 98,
            "cpu_cores": 2,
            "memory": "4GB",
            "local_storage": "10GB",
            "duration": 600,
            "max_retries": 1,
            "failure_count": 0,
            "tags": ["event-failure-target", "retry-branch"],
        },
        {
            "job_id": "J-FAIL-RETRY-OK-001",
            "name": "首次失败后重试成功作业",
            "batch_id": batch_id,
            "molecule_file": "structures/retry/retry_ok.sdf",
            "label_file": "labels/retry/retry_ok.csv",
            "experiment_batch": "EXP-RETRY-OK",
            "arrival_time": 0,
            "priority": 55,
            "cpu_cores": 2,
            "memory": "4GB",
            "local_storage": "10GB",
            "duration": 120,
            "max_retries": 2,
            "failure_count": 1,
            "tags": ["retry-success", "failure-branch"],
        },
        {
            "job_id": "J-FAIL-EXHAUSTED-001",
            "name": "失败次数超过重试上限的终止作业",
            "batch_id": batch_id,
            "molecule_file": "structures/retry/retry-exhausted.sdf",
            "label_file": "labels/retry/retry-exhausted.csv",
            "experiment_batch": "EXP-RETRY-EXHAUSTED",
            "arrival_time": 0,
            "priority": 45,
            "cpu_cores": 2,
            "memory": "4GB",
            "local_storage": "10GB",
            "duration": 90,
            "max_retries": 1,
            "failure_count": 3,
            "tags": ["retry-exhausted", "terminal-failure"],
        },
        {
            "job_id": "J-STARVE-BACKFILL-001",
            "name": "长期等待且存在可回填空隙的饥饿作业",
            "batch_id": batch_id,
            "molecule_file": "structures/starve/backfill_candidate.sdf",
            "label_file": "labels/starve/backfill_candidate.csv",
            "experiment_batch": "EXP-STARVE-BACKFILL",
            "arrival_time": 0,
            "priority": 5,
            "cpu_cores": 2,
            "memory": "8GB",
            "local_storage": "10GB",
            "duration": 1200,
            "max_retries": 0,
            "failure_count": 0,
            "tags": ["hunger-sample", "backfill-recommendation", "acceptance-anchor"],
        },
        {
            "job_id": "J-ERR-BAD-UNIT-001",
            "name": "单位声明无法解析的负样本",
            "batch_id": batch_id,
            "molecule_file": "structures/invalid/bad_unit.sdf",
            "label_file": "labels/invalid/bad_unit.csv",
            "experiment_batch": "EXP-INVALID-UNIT",
            "arrival_time": 0,
            "priority": "normal",
            "cpu_cores": 4,
            "memory": "六十四GB",
            "duration": 60,
            "tags": ["validation-negative-sample"],
        },
        {
            "job_id": "J-ERR-OVERSIZE-001",
            "name": "超过所有节点总量的负样本",
            "batch_id": batch_id,
            "molecule_file": "structures/invalid/oversize.sdf",
            "label_file": "labels/invalid/oversize.csv",
            "experiment_batch": "EXP-INVALID-OVERSIZE",
            "arrival_time": 0,
            "priority": "critical",
            "cpu_cores": 999,
            "memory": "999999GB",
            "local_storage": "999999GB",
            "duration": 60,
            "max_retries": 0,
            "failure_count": 0,
            "tags": ["validation-negative-sample", "oversize"],
        },
    ]


def _dense_jobs(rng: random.Random, batch_id: str, count: int = 36) -> list[dict[str, Any]]:
    jobs: list[dict[str, Any]] = []
    priority_choices = [10, 20, 30, 50, 60, 80]
    for index in range(count):
        cpu = rng.choice([1, 1, 2, 2, 4])
        memory_gb = rng.choice([2, 4, 4, 8, 16])
        memory_declaration = rng.choice([f"{memory_gb}GB", f"{memory_gb * 1024}MB", f"{memory_gb}GiB"])
        storage_gb = rng.choice([10, 20, 50, 100])
        duration = rng.randint(60, 600)
        priority = rng.choice(priority_choices)
        max_retries = rng.choice([0, 0, 1, 1, 2])
        failure_count = rng.choice([0, 0, 0, 1, 1, 2, 3])
        arrival = rng.randint(0, 420)
        jobs.append(
            {
                "job_id": f"J-DENSE-{index + 1:03d}",
                "name": f"密集小作业批量打分 {index + 1:03d}",
                "batch_id": batch_id,
                "molecule_file": f"structures/dense/batch_{index // 8 + 1:02d}/molecule_{index + 1:03d}.sdf",
                "label_file": f"labels/dense/batch_{index // 8 + 1:02d}/scores_{index + 1:03d}.csv",
                "experiment_batch": f"EXP-DENSE-{index // 8 + 1:02d}",
                "arrival_time": arrival,
                "priority": priority,
                "cpu_cores": cpu,
                "memory": memory_declaration,
                "local_storage": f"{storage_gb}GB",
                "duration_seconds": duration,
                "max_retries": max_retries,
                "failure_count": failure_count,
                "tags": ["dense-small", "seed-generated", f"dense-group-{index // 8 + 1}"],
            }
        )
    return jobs


def _event_samples() -> list[dict[str, Any]]:
    return [
        {
            "type": "priority_preempt",
            "time": 120,
            "job_id": "J-CAND-JUMP-001",
            "victim_job_id": "J-PREEMPT-VICTIM-001",
            "priority": 100,
            "reason": "高峰候选化合物打分作业插队，抢占可回填空隙",
        },
        {
            "type": "job_failure",
            "time": 150,
            "job_id": "J-EVENT-FAIL-001",
            "reason": "事件样本注入：执行节点返回分子计算异常",
        },
        {
            "type": "node_failure",
            "time": 240,
            "node_id": "NODE-GPU-RTX-A",
            "duration_seconds": 600,
            "reason": "RTX-A GPU 节点硬件故障，模拟 600 秒不可用后恢复",
        },
    ]


def generate_dataset(seed: int = DEFAULT_SEED) -> dict[str, Any]:
    rng = random.Random(seed)
    batch_id = f"BATCH-MOL-{seed}"
    nodes = _node_declarations(rng)
    jobs = _anchor_jobs(batch_id) + _dense_jobs(rng, batch_id)
    events = _event_samples()
    return {"batch_id": batch_id, "seed": seed, "jobs": jobs, "nodes": nodes, "events": events}


def write_dataset(output_dir: str | Path = "input", seed: int = DEFAULT_SEED) -> Path:
    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    dataset = generate_dataset(seed)
    jobs_document = {
        "batch_id": dataset["batch_id"],
        "seed": seed,
        "scenario": SCENARIO_NAME,
        "jobs": dataset["jobs"],
    }
    nodes_document = {"seed": seed, "nodes": dataset["nodes"]}
    events_document = {"seed": seed, "events": dataset["events"]}
    manifest = {
        "seed": seed,
        "scenario": SCENARIO_NAME,
        "generator": "molecular_scheduler.generator.generate_dataset",
        "coverage": [
            "big-memory-job",
            "dense-small-jobs",
            "retry-success",
            "retry-exhausted",
            "priority-preemption",
            "node-failure-and-recovery",
            "hunger-gap-recommendation",
            "unparseable-and-oversize-declarations",
        ],
        "files": {"jobs": "jobs.json", "nodes": "nodes.json", "events": "events.json"},
    }
    (directory / "jobs.json").write_text(json.dumps(jobs_document, ensure_ascii=False, indent=2), encoding="utf-8")
    (directory / "nodes.json").write_text(json.dumps(nodes_document, ensure_ascii=False, indent=2), encoding="utf-8")
    (directory / "events.json").write_text(json.dumps(events_document, ensure_ascii=False, indent=2), encoding="utf-8")
    (directory / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return directory
