"""按运行清单重放训练并逐轮校验参数更新轨迹。"""

from __future__ import annotations

from pathlib import Path

from .errors import ManifestError
from .manifest import verify_data_hashes
from .model import SmallInstructionModel
from .schemas import load_dataset
from .synthdata import LABEL_TO_ID, TASKS
from .tokenizer import CharTokenizer
from .trainer import TrainConfig, Trainer, set_seed

TOL = 1e-5


def replay_manifest(manifest: dict, data_root: str | Path | None = None) -> dict:
    verify_data_hashes(manifest, root=data_root)
    cfg_dict = dict(manifest["train_config"])
    data_files = manifest["data_files"]
    strata, _ = load_dataset(data_files["train"]["path"])
    validation, _ = load_dataset(data_files["validation"]["path"])
    model_config = manifest["model_config"]

    set_seed(manifest["seed"])
    tokenizer = CharTokenizer.build(
        [sample.text() for stratum in strata.values() for sample in stratum.samples]
        + [sample.output_text for stratum in strata.values() for sample in stratum.samples]
    )
    model = SmallInstructionModel(
        vocab_size=tokenizer.vocab_size,
        hidden_size=model_config["hidden_size"],
        bottleneck=model_config["bottleneck"],
        max_length=model_config["max_length"],
        num_classes=len(LABEL_TO_ID),
        dropout=model_config.get("dropout", 0.0),
    )
    trainable = model.set_freeze(manifest["freeze_base"])
    if trainable != manifest["trainable_parameters"]:
        raise ManifestError(
            f"重放训练参数集合与清单不一致: {trainable} != {manifest['trainable_parameters']}"
        )

    config = TrainConfig(**cfg_dict)
    trainer = Trainer(model, tokenizer, strata, validation, config, list(TASKS))
    failures: list[str] = []
    # 必须先重放保持率校准阶段，才能恢复与清单一致的初始模型状态与锚点。
    warmstart = trainer.warmstart_general_qa(config.warmstart_rounds)
    expected_warmstart = manifest["results"].get("warmstart_logs", [])
    if len(warmstart) != len(expected_warmstart):
        raise ManifestError(
            f"保持率校准轮数不一致: 重放 {len(warmstart)} vs 清单 {len(expected_warmstart)}"
        )
    for actual_ws, expected_ws in zip(warmstart, expected_warmstart):
        if abs(actual_ws["loss"] - expected_ws["loss"]) > TOL:
            failures.append(
                f"保持率校准第 {actual_ws['warmstart_round']} 轮损失不一致"
            )
    expected_logs = manifest["results"]["round_logs"]
    round_traces: list[dict] = []

    for expected in expected_logs:
        actual = trainer.run_round(expected["round_index"])
        for task in trainer.task_names:
            if abs(actual["losses"][task] - expected["losses"][task]) > TOL:
                failures.append(
                    f"第 {actual['round_index']} 轮任务 {task} 损失不一致"
                )
            if abs(actual["gradient_norms"][task] - expected["gradient_norms"][task]) > TOL:
                failures.append(
                    f"第 {actual['round_index']} 轮任务 {task} 梯度范数不一致"
                )
        for task, weight in actual["post_update_weights"].items():
            if abs(weight - expected["post_update_weights"][task]) > TOL:
                failures.append(
                    f"第 {actual['round_index']} 轮任务 {task} 采样权重不一致"
                )
        round_traces.append(
            {
                "round_index": actual["round_index"],
                "losses": actual["losses"],
                "gradient_norms": actual["gradient_norms"],
                "post_update_weights": actual["post_update_weights"],
            }
        )

    actual_validation = trainer.evaluate()
    for task, metric in manifest["results"]["final_validation"].items():
        if abs(actual_validation[task]["loss"] - metric["loss"]) > TOL:
            failures.append(f"验证任务 {task} 损失重放不一致")

    return {
        "replayed": not failures,
        "tolerance": TOL,
        "failures": failures,
        "rounds": round_traces,
        "final_validation": actual_validation,
    }
