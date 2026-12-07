"""Persist orchestration results as queryable JSON and Markdown ledgers."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from .assembler import assemble_queue
from .evaluator import evaluate_depths
from .generator import scenario_checksum
from .model import canonical_json, digest, write_json
from .order_check import compare_consumption_order, serial_reference
from .scheduler import simulate_depth


def run_scenario(scenario: dict[str, Any]) -> dict[str, Any]:
    config = scenario["config"]
    queue = assemble_queue(
        manifest=scenario["manifest"],
        batch_size=int(config["batch_size"]),
        load_time_per_sample=int(config["load_time_per_sample"]),
    )
    compute_durations = list(scenario["step_params"]["compute_durations"])
    comm_durations = list(scenario["step_params"]["comm_durations"])
    if len(compute_durations) != len(queue.batches):
        raise ValueError("compute duration count does not match batch count")
    if len(comm_durations) != len(queue.batches):
        raise ValueError("communication duration count does not match batch count")

    simulations = [
        simulate_depth(
            queue,
            config,
            compute_durations,
            comm_durations,
            int(depth),
        )
        for depth in config["depth_candidates"]
    ]
    recommendation = evaluate_depths(queue, config, simulations)
    serial = serial_reference(queue, compute_durations, comm_durations)
    recommended_simulation = next(
        simulation
        for simulation in simulations
        if simulation["depth"] == recommendation["recommended_depth"]
    )
    order_report = compare_consumption_order(recommended_simulation, serial)

    consumed_segments = [
        sample["segment_id"]
        for step in recommended_simulation["steps"]
        for sample in step["consume"]["samples"]
    ]
    queued_segments = [sample.segment_id for sample in queue.samples]
    binding_ok = (
        consumed_segments == queued_segments
        and len(set(consumed_segments)) == len(consumed_segments)
        and consumed_segments == [sample.segment_id for sample in queue.samples]
    )

    all_capacity_ok = all(
        simulation["metrics"]["capacity_ok"] for simulation in simulations
    )
    all_readiness_guards_ok = all(
        job["finish_not_before_readiness"]
        for simulation in simulations
        for job in simulation["load_jobs"]
    )
    recommended_candidate = next(
        candidate
        for candidate in recommendation["all_candidates"]
        if candidate["depth"] == recommendation["recommended_depth"]
    )
    recommended_peak_ok = (
        recommended_candidate["metrics"]["buffer_peak_samples"]
        <= int(config["buffer_capacity_samples"])
        and recommended_candidate["metrics"]["gpu_peak_per_card_samples"]
        <= int(config["gpu_capacity_per_card_samples"])
    )
    audit_sort_key = lambda item: (
        -item["comm_idle_duration"],
        item["buffer_peak_samples"],
        item["gpu_peak_per_card_samples"],
        item["depth"],
    )
    audit_order_ok = all(
        audit_sort_key(left) <= audit_sort_key(right)
        for left, right in zip(
            recommendation["audit_ranking"],
            recommendation["audit_ranking"][1:],
        )
    )
    short_comm = scenario["boundary_coverage"]["short_comm_window"]
    short_comm_step = recommended_simulation["steps"][short_comm["step"]]
    short_comm_ok = (
        short_comm_step["comm"]["step_comm_duration"] == short_comm["duration"]
    )
    buffer_exact_full_ok = any(
        event["reached_buffer_cap"]
        and event["buffer_after_samples"]
        == int(config["buffer_capacity_samples"])
        and event["gpu_after_samples"]
        == [
            int(config["gpu_capacity_per_card_samples"])
            for _ in range(int(config["gpu_count"]))
        ]
        for event in recommended_simulation["cap_hit_events"]
    )
    undersized_last_ok = (
        queue.summary["last_batch_sample_count"] < int(config["batch_size"])
    )

    checks = [
        {
            "name": "queue_binding_one_to_one",
            "ok": binding_ok,
            "detail": "装配队列样本与各步骤消费样本逐项一致且无重复。",
        },
        {
            "name": "readiness_guard",
            "ok": all_readiness_guards_ok,
            "detail": "所有深度下预取完成时刻均不早于批次就绪时刻。",
        },
        {
            "name": "capacity_limits",
            "ok": all_capacity_ok,
            "detail": "所有深度的运行峰值均未超过样本缓冲或每卡显存上限。",
        },
        {
            "name": "recommended_peak_within_limits",
            "ok": recommended_peak_ok,
            "detail": (
                f"推荐深度 {recommendation['recommended_depth']} 的缓冲峰值 "
                f"{recommended_candidate['metrics']['buffer_peak_samples']} <= "
                f"{config['buffer_capacity_samples']}，显存峰值 "
                f"{recommended_candidate['metrics']['gpu_peak_per_card_samples']} <= "
                f"{config['gpu_capacity_per_card_samples']}。"
            ),
        },
        {
            "name": "audit_order",
            "ok": audit_order_ok,
            "detail": "审计序满足空闲降序、同空闲缓冲峰值升序。",
        },
        {
            "name": "serial_order_consistency",
            "ok": order_report["consistent"],
            "detail": "重叠编排样本消费序列与串行参照完全一致。",
        },
        {
            "name": "short_comm_boundary",
            "ok": short_comm_ok,
            "detail": (
                f"步骤 {short_comm['step']} 的极短通信窗为 "
                f"{short_comm['duration']}。"
            ),
        },
        {
            "name": "buffer_exactly_full_boundary",
            "ok": buffer_exact_full_ok,
            "detail": "推荐深度下同时触及样本缓冲与每卡显存上限。",
        },
        {
            "name": "undersized_last_batch_boundary",
            "ok": undersized_last_ok,
            "detail": (
                f"末批次 {queue.batches[-1].batch_id if queue.batches else '-'} "
                f"仅有 {queue.summary['last_batch_sample_count']} 个样本。"
            ),
        },
    ]

    result = {
        "schema_version": "1.0.0",
        "input_checksum": scenario_checksum(scenario),
        "generator": scenario["generator"],
        "config": config,
        "boundary_coverage": scenario["boundary_coverage"],
        "queue": queue.to_dict(),
        "simulations": {
            str(simulation["depth"]): simulation for simulation in simulations
        },
        "recommendation": recommendation,
        "serial_reference": serial,
        "order_consistency": order_report,
        "acceptance_checks": checks,
        "acceptance_ok": all(check["ok"] for check in checks),
    }
    return result


def _build_index(result: dict[str, Any]) -> dict[str, Any]:
    recommended_depth = str(result["recommendation"]["recommended_depth"])
    by_step: dict[str, Any] = {}
    by_batch: dict[str, Any] = {}
    batches = result["queue"]["batches"]

    for batch in batches:
        batch_id = batch["batch_id"]
        by_batch[batch_id] = {
            "batch_id": batch_id,
            "step": batch["step"],
            "sample_count": batch["sample_count"],
            "readiness": batch["readiness"],
            "source_terminal_ids": batch["source_terminal_ids"],
            "samples": batch["samples"],
            "by_depth": {},
        }

    for depth, simulation in result["simulations"].items():
        deferred_by_batch: dict[str, list[dict[str, Any]]] = {}
        block_by_batch: dict[str, list[dict[str, Any]]] = {}
        cap_by_batch: dict[str, list[dict[str, Any]]] = {}

        for step_record in simulation["steps"]:
            for deferred in step_record["prefetch"]["deferred_batches"]:
                deferred_by_batch.setdefault(deferred["batch_id"], []).append(
                    {
                        "step": step_record["step"],
                        "status": deferred["status"],
                        "reason": deferred["reason"],
                        "constraints": deferred["constraints"],
                    }
                )
        for block in simulation["block_events"]:
            batch_id = block.get("batch_id")
            if batch_id:
                block_by_batch.setdefault(batch_id, []).append(block)
        for event in simulation["cap_hit_events"]:
            cap_by_batch.setdefault(event["batch_id"], []).append(event)

        for batch in batches:
            batch_id = batch["batch_id"]
            by_batch[batch_id]["by_depth"][depth] = {
                "load_job": next(
                    (
                        job
                        for job in simulation["load_jobs"]
                        if job["batch_id"] == batch_id
                    ),
                    None,
                ),
                "reservation_events": [
                    event
                    for event in simulation["occupancy_events"]
                    if event["batch_id"] == batch_id
                    and event["kind"] != "consume"
                ],
                "consume_event": next(
                    (
                        event
                        for event in simulation["occupancy_events"]
                        if event["batch_id"] == batch_id
                        and event["kind"] == "consume"
                    ),
                    None,
                ),
                "deferred_in_gaps": deferred_by_batch.get(batch_id, []),
                "buffered_full_at": [
                    {
                        "time": event["time"],
                        "step": event["step"],
                        "buffer_after_samples": event["buffer_after_samples"],
                        "gpu_after_samples": event["gpu_after_samples"],
                        "reached_buffer_cap": event["reached_buffer_cap"],
                    }
                    for event in cap_by_batch.get(batch_id, [])
                ],
                "all_block_events": block_by_batch.get(batch_id, []),
            }

        for step_record in simulation["steps"]:
            step = str(step_record["step"])
            batch_id = step_record["consume"]["batch_id"]
            entry = by_step.setdefault(
                step,
                {
                    "step": step_record["step"],
                    "batch_id": batch_id,
                    "recommended_depth": recommended_depth == depth,
                    "by_depth": {},
                },
            )
            cap_events = [
                event
                for event in simulation["cap_hit_events"]
                if event["step"] == step_record["step"]
            ]
            entry["by_depth"][depth] = {
                "consume": step_record["consume"],
                "compute": step_record["compute"],
                "comm": step_record["comm"],
                "prefetch": step_record["prefetch"],
                "overlap": step_record["overlap"],
                "occupancy": step_record["occupancy"],
                "starvation_wait": step_record["starvation_wait"],
                "why_not_inserted": step_record["prefetch"][
                    "deferred_batches"
                ],
                "cap_hit_events_for_step": cap_events,
            }

    return {
        "recommended_depth": recommended_depth,
        "by_step": dict(sorted(by_step.items(), key=lambda item: int(item[0]))),
        "by_batch": by_batch,
        "locator_hints": {
            "step": "index.by_step[<step>].by_depth[<depth>]",
            "batch": "index.by_batch[<batch_id>].by_depth[<depth>]",
            "not_inserted": "why_not_inserted / deferred_in_gaps",
            "capacity": "cap_hit_events_for_step / buffered_full_at",
        },
    }


def finalize_ledger(result: dict[str, Any]) -> dict[str, Any]:
    ledger = dict(result)
    ledger["index"] = _build_index(result)
    payload_without_integrity = {
        key: value for key, value in ledger.items() if key != "integrity"
    }
    ledger["integrity"] = {
        "algorithm": "sha256",
        "payload_sha256": digest(payload_without_integrity),
    }
    return ledger


def verify_ledger(result: dict[str, Any], ledger: dict[str, Any]) -> dict[str, Any]:
    regenerated = finalize_ledger(result)
    actual_payload = {
        key: value for key, value in ledger.items() if key != "integrity"
    }
    regenerated_payload = {
        key: value for key, value in regenerated.items() if key != "integrity"
    }
    payload_equal = canonical_json(actual_payload) == canonical_json(
        regenerated_payload
    )
    recorded_hash = ledger.get("integrity", {}).get("payload_sha256")
    recalculated_hash = digest(actual_payload)
    return {
        "ok": payload_equal and recorded_hash == recalculated_hash,
        "payload_equal": payload_equal,
        "recorded_payload_sha256": recorded_hash,
        "recalculated_payload_sha256": recalculated_hash,
        "acceptance_ok": bool(result.get("acceptance_ok")),
    }


def write_outputs(
    output_dir: Path,
    scenario: dict[str, Any],
    result: dict[str, Any],
) -> dict[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    ledger = finalize_ledger(result)
    input_path = output_dir / "input.json"
    ledger_path = output_dir / "ledger.json"
    markdown_path = output_dir / "ledger.md"
    timeline_path = output_dir / "timeline.csv"
    recommendation_path = output_dir / "recommendation.json"

    write_json(input_path, scenario)
    write_json(ledger_path, ledger)
    write_json(
        recommendation_path,
        {
            "recommended_depth": result["recommendation"]["recommended_depth"],
            "recommendation_basis": result["recommendation"][
                "recommendation_basis"
            ],
            "audit_order_basis": result["recommendation"]["audit_order_basis"],
            "audit_ranking": result["recommendation"]["audit_ranking"],
            "preference_ranking": result["recommendation"][
                "preference_ranking"
            ],
            "acceptance_checks": result["acceptance_checks"],
        },
    )
    markdown_path.write_text(render_markdown(result), encoding="utf-8")
    write_timeline_csv(timeline_path, result)
    return {
        "input": input_path,
        "ledger": ledger_path,
        "markdown": markdown_path,
        "timeline_csv": timeline_path,
        "recommendation": recommendation_path,
    }


def write_timeline_csv(path: Path, result: dict[str, Any]) -> None:
    depth = str(result["recommendation"]["recommended_depth"])
    simulation = result["simulations"][depth]
    fields = [
        "step",
        "batch_id",
        "sample_count",
        "readiness",
        "consume_time",
        "compute_end",
        "comm_start",
        "comm_end",
        "comm_overlap_duration",
        "comm_uncovered_duration",
        "actionable_idle_duration",
        "inserted_sample_count",
        "inserted_batches",
        "deferred_batches",
        "buffer_after_gap_samples",
        "gpu_after_gap_samples",
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for step in simulation["steps"]:
            writer.writerow(
                {
                    "step": step["step"],
                    "batch_id": step["consume"]["batch_id"],
                    "sample_count": step["consume"]["sample_count"],
                    "readiness": step["consume"]["readiness"],
                    "consume_time": step["consume"]["consume_time"],
                    "compute_end": step["compute"]["end"],
                    "comm_start": step["comm"]["start"],
                    "comm_end": step["comm"]["end"],
                    "comm_overlap_duration": step["overlap"]["duration"],
                    "comm_uncovered_duration": step["overlap"]["idle_duration"],
                    "actionable_idle_duration": step["overlap"][
                        "actionable_idle_duration"
                    ],
                    "inserted_sample_count": step["prefetch"][
                        "inserted_sample_count"
                    ],
                    "inserted_batches": " ".join(
                        job["batch_id"] for job in step["prefetch"]["gap_jobs"]
                    ),
                    "deferred_batches": " ".join(
                        item["batch_id"]
                        for item in step["prefetch"]["deferred_batches"]
                    ),
                    "buffer_after_gap_samples": step["occupancy"][
                        "after_gap_buffer_samples"
                    ],
                    "gpu_after_gap_samples": step["occupancy"][
                        "after_gap_gpu_samples"
                    ],
                }
            )


def render_markdown(result: dict[str, Any]) -> str:
    recommendation = result["recommendation"]
    depth = str(recommendation["recommended_depth"])
    simulation = result["simulations"][depth]
    lines = [
        "# 预取编排账目",
        "",
        f"- 输入校验和：`{result['input_checksum']}`",
        f"- 固定种子：`{result['generator']['seed']}`",
        f"- 推荐预取深度：`{recommendation['recommended_depth']}`",
        f"- 验收状态：`{'PASS' if result['acceptance_ok'] else 'FAIL'}`",
        "",
        "## 推荐依据",
        "",
        recommendation["recommendation_basis"],
        "",
        recommendation["audit_order_basis"],
        "",
        "| 深度 | 可行动空闲 | 到达等待 | 容量阻塞 | 排空空窗 | 缓冲峰值 | 显存峰值 | 声明包络可行 | 审计序 |",
        "|---:|---:|---:|---:|---:|---:|---:|---|---:|",
    ]
    for item in recommendation["audit_ranking"]:
        lines.append(
            "| {depth} | {idle} | {arrival} | {capacity} | {drain} | "
            "{buffer} | {gpu} | {feasible} | {order} |".format(
                depth=item["depth"],
                idle=item["comm_idle_duration"],
                arrival=item["arrival_idle_duration"],
                capacity=item["capacity_idle_duration"],
                drain=item["drain_idle_duration"],
                buffer=item["buffer_peak_samples"],
                gpu=item["gpu_peak_per_card_samples"],
                feasible="是" if item["declared_capacity_feasible"] else "否",
                order=item["audit_order"],
            )
        )

    lines.extend(
        [
            "",
            "## 异常清单",
            "",
            "| manifest_index | 终端 | 片段 | 原因 | 决策 |",
            "|---:|---|---|---|---|",
        ]
    )
    for anomaly in result["queue"]["anomalies"]:
        lines.append(
            "| {manifest_index} | {terminal_id} | {segment_id} | {reason} | "
            "{action} |".format(**anomaly)
        )

    lines.extend(
        [
            "",
            "## 推荐深度逐步骤时间线",
            "",
            "| 步骤 | 批次 | 样本 | 消费时刻 | 通信窗 | 预取重叠 | 可行动空闲 | 插入样本 | 插入批次 | 缓冲/显存占用 |",
            "|---:|---|---:|---:|---|---:|---:|---:|---|---|",
        ]
    )
    for step in simulation["steps"]:
        comm = f"[{step['comm']['start']}, {step['comm']['end']})"
        inserted_batches = ",".join(
            job["batch_id"] for job in step["prefetch"]["gap_jobs"]
        ) or "-"
        lines.append(
            "| {step} | {batch} | {samples} | {consume} | {comm} | {overlap} | "
            "{idle} | {inserted} | {batches} | {buffer}/{gpu} |".format(
                step=step["step"],
                batch=step["consume"]["batch_id"],
                samples=step["consume"]["sample_count"],
                consume=step["consume"]["consume_time"],
                comm=comm,
                overlap=step["overlap"]["duration"],
                idle=step["overlap"]["actionable_idle_duration"],
                inserted=step["prefetch"]["inserted_sample_count"],
                batches=inserted_batches,
                buffer=step["occupancy"]["after_gap_buffer_samples"],
                gpu=step["occupancy"]["after_gap_gpu_samples"],
            )
        )

    lines.extend(
        [
            "",
            "## 缓冲上限命中",
            "",
            "| 时刻 | 步骤 | 批次 | 事件 | 缓冲后 | 每卡显存后 | 缓冲满 |",
            "|---:|---:|---|---|---:|---|---|",
        ]
    )
    if simulation["cap_hit_events"]:
        for event in simulation["cap_hit_events"]:
            lines.append(
                "| {time} | {step} | {batch} | {kind} | {buffer} | {gpu} | {full} |".format(
                    time=event["time"],
                    step=event["step"],
                    batch=event["batch_id"],
                    kind=event["kind"],
                    buffer=event["buffer_after_samples"],
                    gpu=event["gpu_after_samples"],
                    full="是" if event["reached_buffer_cap"] else "否",
                )
            )
    else:
        lines.append("| - | - | - | 未触及上限 | - | - | - |")

    lines.extend(
        [
            "",
            "## 串行顺序核对",
            "",
            f"- 一致：`{result['order_consistency']['consistent']}`",
            f"- 并行消费序列摘要：`{result['order_consistency']['parallel_order_digest']}`",
            f"- 串行消费序列摘要：`{result['order_consistency']['serial_order_digest']}`",
            f"- 重排步骤：`{result['order_consistency']['mismatched_steps']}`",
            f"- 重复消费步骤：`{result['order_consistency']['duplicate_consumption_steps']}`",
            "",
            "## 验收检查",
            "",
        ]
    )
    for check in result["acceptance_checks"]:
        lines.append(
            f"- [{'x' if check['ok'] else ' '}] {check['name']}: {check['detail']}"
        )
    lines.append("")
    return "\n".join(lines)
