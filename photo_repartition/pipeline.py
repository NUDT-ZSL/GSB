"""端到端编排：解析 -> 统计 -> 采样 -> 拆分 -> 分配 -> 核对 -> 持久化。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .assignment import execute_repartition
from .config import (
    DEFAULT_DATA_DIR,
    DEFAULT_MIN_SAMPLE,
    DEFAULT_SAMPLE_RATE,
    DEFAULT_SEED,
    DEFAULT_SKEW_THRESHOLD,
    DEFAULT_STORE_DIR,
    METADATA_FILE,
)
from .parser import find_duplicate_replica_ids, parse_metadata
from .persistence import ResultStore
from .report import render_markdown_report
from .sampling import estimate_directory_bytes
from .serialization import load_initial_node_mapping, to_plain
from .stats import directory_statistics, evaluate_skew, max_average_ratio, node_statistics
from .subpartition import build_split_plan, partition_level_balance
from .subpartition import identify_overloaded
from .verification import (
    build_change_set,
    verify_byte_conservation,
    verify_split_conservation,
    verify_unique_assignment,
)


@dataclass(frozen=True, slots=True)
class PipelineConfig:
    data_dir: Path = DEFAULT_DATA_DIR
    store_dir: Path = DEFAULT_STORE_DIR
    seed: int = DEFAULT_SEED
    sample_rate: float = DEFAULT_SAMPLE_RATE
    min_sample: int = DEFAULT_MIN_SAMPLE
    skew_threshold: float = DEFAULT_SKEW_THRESHOLD


def _node_ratios(node_stats) -> dict[str, object]:
    bytes_by_node = {node: stat.total_bytes for node, stat in node_stats.items()}
    counts_by_node = {node: stat.replica_count for node, stat in node_stats.items()}
    byte_ratio, byte_heaviest, byte_average = max_average_ratio(bytes_by_node)
    count_ratio, count_heaviest, count_average = max_average_ratio(counts_by_node)
    return {
        "byte_max_avg_ratio": byte_ratio,
        "byte_heaviest_node": byte_heaviest,
        "byte_average": byte_average,
        "count_max_avg_ratio": count_ratio,
        "count_heaviest_node": count_heaviest,
        "count_average": count_average,
    }


def run_pipeline(config: PipelineConfig | None = None) -> dict[str, object]:
    config = config or PipelineConfig()
    store = ResultStore(config.store_dir)

    parse_result = parse_metadata(Path(config.data_dir) / METADATA_FILE)
    records = parse_result.accepted
    duplicates = find_duplicate_replica_ids(records)
    if duplicates:
        raise ValueError(f"检测到重复副本标识: {sorted(duplicates)}")

    initial_directory_node = load_initial_node_mapping(config.data_dir)
    initial_node_by_replica = {
        record.replica_id: initial_directory_node[record.directory_label]
        for record in records
    }
    nodes = tuple(sorted(set(initial_directory_node.values())))

    directory_stats = directory_statistics(records)
    skew_evaluation = evaluate_skew(directory_stats)
    initial_node_stats = node_statistics(records, initial_node_by_replica)
    initial_node_ratios = _node_ratios(initial_node_stats)

    sampling_result = estimate_directory_bytes(
        records=records,
        directory_stats=directory_stats,
        sample_rate=config.sample_rate,
        min_sample=config.min_sample,
        seed=config.seed,
    )
    low_confidence = sampling_result["low_confidence_directories"]
    low_confidence_overrides = {
        label: {
            "estimated_bytes": sampling_result["estimates"][label].estimated_bytes,
            "effective_bytes": sampling_result["estimates"][label].effective_bytes,
            "sample_count": sampling_result["estimates"][label].sample_count,
            "action": "样本量低于下限，拆分决策改用全量精确字节数",
        }
        for label in low_confidence
    }

    decisions = identify_overloaded(
        sampling_result["estimates"],
        true_average_bytes=skew_evaluation["byte_average"],
        threshold=config.skew_threshold,
    )
    split_plan = build_split_plan(records, decisions, salt=f"salt-{config.seed}")
    partition_balance = partition_level_balance(records, split_plan)

    assignment = execute_repartition(
        records=records,
        initial_node_by_replica=initial_node_by_replica,
        nodes=nodes,
        split_plan=split_plan,
    )
    final_node_by_replica = assignment["final_node_by_replica"]
    final_node_stats = node_statistics(records, final_node_by_replica)
    final_node_ratios = _node_ratios(final_node_stats)

    uniqueness = verify_unique_assignment(records, final_node_by_replica)
    change_set = build_change_set(
        records, initial_node_by_replica, final_node_by_replica
    )
    split_conservation = verify_split_conservation(records, split_plan)
    byte_conservation = verify_byte_conservation(
        initial_load={node: stat.total_bytes for node, stat in initial_node_stats.items()},
        final_load=dict(assignment["final_load_by_node"]),
    )

    before_ratio = initial_node_ratios["byte_max_avg_ratio"]
    after_ratio = final_node_ratios["byte_max_avg_ratio"]
    balance_improved = after_ratio < before_ratio

    replica_assignments = {
        record.replica_id: {
            "file_path": record.file_path,
            "directory_label": record.directory_label,
            "subpartition_id": assignment["subpartition_by_replica"][record.replica_id],
            "initial_node": initial_node_by_replica[record.replica_id],
            "current_node": final_node_by_replica[record.replica_id],
            "size_bytes": record.size_bytes,
        }
        for record in sorted(records, key=lambda item: item.replica_id)
    }
    node_inventory = {
        node: sorted(stat.replica_ids)
        for node, stat in sorted(final_node_stats.items())
    }

    bundle = {
        "config": {
            "seed": config.seed,
            "sample_rate": config.sample_rate,
            "min_sample": config.min_sample,
            "skew_threshold": config.skew_threshold,
            "data_dir": str(config.data_dir),
            "store_dir": str(config.store_dir),
        },
        "parse_summary": {
            "accepted_count": parse_result.accepted_count,
            "rejected_count": parse_result.rejected_count,
            "rejected_lines": to_plain(parse_result.rejected),
            "duplicate_replica_ids": to_plain(sorted(duplicates)),
        },
        "directory_stats": to_plain(directory_stats),
        "skew_evaluation": to_plain(skew_evaluation),
        "sampling_estimation": to_plain(sampling_result),
        "low_confidence_overrides": to_plain(low_confidence_overrides),
        "overload_decisions": to_plain(decisions),
        "split_plan": to_plain(split_plan),
        "partition_level_balance": to_plain(partition_balance),
        "assignment_steps": to_plain(assignment["assignment_steps"]),
        "node_by_subpartition": to_plain(assignment["node_by_subpartition"]),
        "initial_node_stats": to_plain(initial_node_stats),
        "final_node_stats": to_plain(final_node_stats),
        "initial_node_balance": to_plain(initial_node_ratios),
        "final_node_balance": to_plain(final_node_ratios),
        "balance_comparison": {
            "before_byte_max_avg_ratio": before_ratio,
            "after_byte_max_avg_ratio": after_ratio,
            "absolute_reduction": before_ratio - after_ratio,
            "strictly_improved": balance_improved,
        },
        "uniqueness_check": to_plain(uniqueness),
        "change_set": to_plain(change_set),
        "split_conservation": to_plain(split_conservation),
        "byte_conservation": to_plain(byte_conservation),
    }

    store.write("parse_summary.json", bundle["parse_summary"])
    store.write("directory_stats.json", bundle["directory_stats"])
    store.write("skew_evaluation.json", bundle["skew_evaluation"])
    store.write("sampling_estimation.json", bundle["sampling_estimation"])
    store.write("low_confidence_overrides.json", bundle["low_confidence_overrides"])
    store.write("overload_decisions.json", bundle["overload_decisions"])
    store.write("split_plan.json", bundle["split_plan"])
    store.write("partition_level_balance.json", bundle["partition_level_balance"])
    store.write("assignment_steps.json", bundle["assignment_steps"])
    store.write("node_by_subpartition.json", bundle["node_by_subpartition"])
    store.write("initial_node_stats.json", bundle["initial_node_stats"])
    store.write("final_node_stats.json", bundle["final_node_stats"])
    store.write("balance_comparison.json", bundle["balance_comparison"])
    store.write("uniqueness_check.json", bundle["uniqueness_check"])
    store.write("change_set.json", bundle["change_set"])
    store.write("split_conservation.json", bundle["split_conservation"])
    store.write("byte_conservation.json", bundle["byte_conservation"])
    store.write("replica_assignments.json", replica_assignments)
    store.write("node_inventory.json", node_inventory)
    store.write("report.md", render_markdown_report(bundle))

    return bundle
