from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .config import utc_now, write_json
from .db import ExperimentDB


def _pct(value: float) -> str:
    return f"{value * 100.0:.2f}%"


def _pp(value: float) -> str:
    return f"{value * 100.0:+.2f} pp"


def _fmt_bytes(value: int) -> str:
    if value >= 1024 * 1024:
        return f"{value / (1024 * 1024):.3f} MB ({value} bytes)"
    if value >= 1024:
        return f"{value / 1024:.1f} KB ({value} bytes)"
    return f"{value} bytes"


def _latest_benchmarks(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    latest: dict[tuple[str, int], dict[str, Any]] = {}
    for row in rows:
        key = (row["model_id"], int(row["batch_size"]))
        if key not in latest or int(row["id"]) >= int(latest[key]["id"]):
            latest[key] = row
    return sorted(latest.values(), key=lambda item: (item["model_id"], item["batch_size"]))


def generate_report(
    db: ExperimentDB,
    output_dir: str | Path,
    *,
    pipeline_id: str,
) -> dict[str, Any]:
    records = db.stage_records(pipeline_id)
    missing = [stage for stage in ("baseline", "quantized", "distilled") if stage not in records]
    if missing:
        raise RuntimeError(f"missing experiment records for stages: {', '.join(missing)}")

    baseline = records["baseline"]
    quantized = records["quantized"]
    distilled = records["distilled"]
    dataset_ids = {record["dataset_id"] for record in records.values()}
    manifest_hashes = {record["dataset_manifest_sha256"] for record in records.values()}
    if len(dataset_ids) != 1 or len(manifest_hashes) != 1:
        raise RuntimeError(
            "the three stages were evaluated on different validation sets; "
            "report would not be comparable"
        )

    validation_manifest = json.loads(baseline["validation_manifest_json"])
    base_accuracy = float(baseline["accuracy"])
    base_latency = float(baseline["avg_latency_ms"])
    base_size = int(baseline["model_size_bytes"])

    stages = []
    for stage_name, record in (
        ("baseline", baseline),
        ("quantized", quantized),
        ("distilled", distilled),
    ):
        accuracy = float(record["accuracy"])
        latency = float(record["avg_latency_ms"])
        size = int(record["model_size_bytes"])
        stage = {
            "stage": stage_name,
            "model_id": record["model_id"],
            "model_path": record["model_path"],
            "model_size_bytes": size,
            "model_size_human": _fmt_bytes(size),
            "accuracy": accuracy,
            "accuracy_percent": accuracy * 100.0,
            "accuracy_delta_vs_baseline": accuracy - base_accuracy,
            "accuracy_delta_vs_baseline_pp": (accuracy - base_accuracy) * 100.0,
            "accuracy_loss_vs_baseline_pp": (base_accuracy - accuracy) * 100.0,
            "avg_latency_ms": latency,
            "latency_p50_ms": float(record["latency_p50_ms"]),
            "latency_p95_ms": float(record["latency_p95_ms"]),
            "latency_p99_ms": float(record["latency_p99_ms"]),
            "latency_speedup_vs_baseline": base_latency / latency if latency else 0.0,
            "size_ratio_vs_baseline": size / base_size if base_size else 0.0,
            "size_compression_ratio_vs_baseline": 1.0 - (size / base_size) if base_size else 0.0,
            "dataset_id": record["dataset_id"],
            "dataset_manifest_path": record["dataset_manifest_path"],
            "dataset_manifest_sha256": record["dataset_manifest_sha256"],
            "metrics": json.loads(record["metrics_json"]),
        }
        stages.append(stage)

    quant_stage = stages[1]
    distill_stage = stages[2]
    distill_stage["accuracy_recovery_vs_quantized"] = (
        distill_stage["accuracy"] - quant_stage["accuracy"]
    )
    distill_stage["accuracy_recovery_vs_quantized_pp"] = (
        distill_stage["accuracy"] - quant_stage["accuracy"]
    ) * 100.0

    current_model_ids = {stage["model_id"] for stage in stages}
    benchmark_rows = [
        row
        for row in _latest_benchmarks(db.benchmarks(pipeline_id))
        if row["model_id"] in current_model_ids
    ]
    benchmarks = []
    stage_by_model = {stage["model_id"]: stage["stage"] for stage in stages}
    for row in benchmark_rows:
        benchmarks.append(
            {
                "benchmark_id": int(row["id"]),
                "run_id": row["run_id"],
                "config_id": row["config_id"],
                "stage": stage_by_model.get(row["model_id"]),
                "model_id": row["model_id"],
                "batch_size": int(row["batch_size"]),
                "batch_count": int(row["batch_count"]),
                "throughput_images_per_sec": float(row["throughput_images_per_sec"]),
                "batch_latency_p50_ms": float(row["latency_p50_ms"]),
                "batch_latency_p95_ms": float(row["latency_p95_ms"]),
                "batch_latency_p99_ms": float(row["latency_p99_ms"]),
                "per_image_latency_p50_ms": float(row["per_image_latency_p50_ms"]),
                "per_image_latency_p95_ms": float(row["per_image_latency_p95_ms"]),
                "per_image_latency_p99_ms": float(row["per_image_latency_p99_ms"]),
            }
        )
    stage_order = {"baseline": 0, "quantized": 1, "distilled": 2}
    benchmarks.sort(
        key=lambda item: (
            stage_order.get(item["stage"], 9),
            item["model_id"],
            item["batch_size"],
        )
    )

    recommendation = _recommend(stages)
    report = {
        "report_version": "plankton-compression-report-v1",
        "generated_at": utc_now(),
        "pipeline_id": pipeline_id,
        "validation_set": {
            "dataset_id": baseline["dataset_id"],
            "manifest_path": baseline["dataset_manifest_path"],
            "manifest_sha256": baseline["dataset_manifest_sha256"],
            "num_samples": int(baseline["validation_samples"]),
            "class_names": validation_manifest["class_names"],
            "label_distribution": validation_manifest["label_distribution"],
            "image_size": [
                validation_manifest["image_width"],
                validation_manifest["image_height"],
            ],
            "manifest": validation_manifest,
        },
        "stages": stages,
        "accuracy_deltas": {
            "quantized_vs_baseline_pp": quant_stage["accuracy_delta_vs_baseline_pp"],
            "distilled_vs_baseline_pp": distill_stage["accuracy_delta_vs_baseline_pp"],
            "distilled_recovery_vs_quantized_pp": distill_stage[
                "accuracy_recovery_vs_quantized_pp"
            ],
            "quantized_accuracy_loss_pp": quant_stage[
                "accuracy_loss_vs_baseline_pp"
            ],
            "distilled_accuracy_loss_pp": distill_stage[
                "accuracy_loss_vs_baseline_pp"
            ],
        },
        "benchmarks": benchmarks,
        "recommendation": recommendation,
    }

    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    json_path = output / "compression_comparison.json"
    markdown_path = output / "compression_comparison.md"
    write_json(json_path, report)
    markdown_path.write_text(_markdown(report), encoding="utf-8", newline="\n")
    report["json_path"] = str(json_path)
    report["markdown_path"] = str(markdown_path)
    return report


def _recommend(stages: list[dict[str, Any]]) -> dict[str, Any]:
    quant = stages[1]
    distill = stages[2]
    if (
        distill["accuracy"] >= quant["accuracy"]
        and distill["model_size_bytes"] <= quant["model_size_bytes"] * 1.05
    ):
        return {
            "recommended_stage": "distilled",
            "model_id": distill["model_id"],
            "reason": (
                "蒸馏 int8 模型在保持量化体积的同时，验证集准确率不低于量化模型；"
                "适合采样船边缘部署。"
            ),
        }
    if quant["accuracy"] >= 0.95 * stages[0]["accuracy"]:
        return {
            "recommended_stage": "quantized",
            "model_id": quant["model_id"],
            "reason": "量化模型体积最小且精度损失可接受，适合受限边缘设备。",
        }
    return {
        "recommended_stage": "baseline",
        "model_id": stages[0]["model_id"],
        "reason": "压缩模型精度损失过大，建议优先保证识别精度。",
    }


def _markdown(report: dict[str, Any]) -> str:
    validation = report["validation_set"]
    stages = report["stages"]
    lines = [
        "# 浮游生物分类模型压缩部署对比报告",
        "",
        f"- 生成时间：{report['generated_at']}",
        f"- 流水线：`{report['pipeline_id']}`",
        f"- 验证集清单：`{validation['manifest_path']}`",
        f"- 验证集 SHA256：`{validation['manifest_sha256']}`",
        f"- 数据集标识：`{validation['dataset_id']}`",
        f"- 验证样本数：{validation['num_samples']}",
        f"- 图像尺寸：{validation['image_size'][0]} × {validation['image_size'][1]}（灰度）",
        f"- 类别：{', '.join(validation['class_names'])}",
        "",
        "## 三阶段指标",
        "",
        "| 阶段 | 模型标识 | 准确率 | 相对基准精度变化 | 平均单张延迟 (ms) | 延迟加速比 | 模型体积 | 相对基准体积压缩比 |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for stage in stages:
        delta = "基准" if stage["stage"] == "baseline" else _pp(
            stage["accuracy_delta_vs_baseline"]
        )
        lines.append(
            "| {stage} | `{model_id}` | {accuracy} | {delta} | {latency:.3f} | "
            "{speedup:.3f}× | {size} | {compression} |".format(
                stage=stage["stage"],
                model_id=stage["model_id"],
                accuracy=_pct(stage["accuracy"]),
                delta=delta,
                latency=stage["avg_latency_ms"],
                speedup=stage["latency_speedup_vs_baseline"],
                size=stage["model_size_human"],
                compression=_pct(stage["size_compression_ratio_vs_baseline"]),
            )
        )
    lines.extend(
        [
            "",
            f"- 量化模型相对基准精度损失：{stages[1]['accuracy_loss_vs_baseline_pp']:.2f} pp",
            f"- 蒸馏模型相对量化模型精度恢复量：{_pp(stages[2]['accuracy_recovery_vs_quantized'])}",
            f"- 蒸馏模型相对基准精度损失：{stages[2]['accuracy_loss_vs_baseline_pp']:.2f} pp",
            "",
            "## 模型文件",
            "",
        ]
    )
    for stage in stages:
        lines.append(
            f"- {stage['stage']}：`{stage['model_path']}`，"
            f"{stage['model_size_bytes']} bytes，模型标识 `{stage['model_id']}`"
        )

    lines.extend(["", "## 批量压测", ""])
    if report["benchmarks"]:
        lines.extend(
            [
                "| 阶段 | 模型标识 | 批大小 | 批数 | 吞吐量 (images/s) | 批次延迟 P50 (ms) | 批次延迟 P95 (ms) | 批次延迟 P99 (ms) | 单图延迟 P50 (ms) |",
                "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for item in report["benchmarks"]:
            lines.append(
                "| {stage} | `{model_id}` | {batch_size} | {batch_count} | {throughput:.2f} | "
                "{p50:.2f} | {p95:.2f} | {p99:.2f} | {per_image:.2f} |".format(
                    stage=item["stage"] or "unknown",
                    model_id=item["model_id"],
                    batch_size=item["batch_size"],
                    batch_count=item["batch_count"],
                    throughput=item["throughput_images_per_sec"],
                    p50=item["batch_latency_p50_ms"],
                    p95=item["batch_latency_p95_ms"],
                    p99=item["batch_latency_p99_ms"],
                    per_image=item["per_image_latency_p50_ms"],
                )
            )
    else:
        lines.append("- 尚无压测记录。")

    recommendation = report["recommendation"]
    lines.extend(
        [
            "",
            "## 部署建议",
            "",
            f"- 推荐配置：**{recommendation['recommended_stage']}**",
            f"- 推荐模型标识：`{recommendation['model_id']}`",
            f"- 理由：{recommendation['reason']}",
            "",
            "> 所有阶段均使用同一份固定种子生成的验证集清单与逐张推理路径；"
            "延迟为单张预处理后前向推理的平均耗时，模型体积为持久化权重文件的实际字节数。",
            "",
        ]
    )
    return "\n".join(lines)
