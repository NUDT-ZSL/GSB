"""Generate deterministic sample models, preference pairs and a config file."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dpo_training.model import BigramLanguageModel  # noqa: E402


VOCAB = (
    "<eos>",
    "context_a",
    "context_b",
    "context_c",
    "context_d",
    "context_e",
    "context_f",
    "inspect",
    "lockout",
    "tag",
    "verify",
    "ppe",
    "execute",
    "skip",
    "omit",
    "chat",
    "extra",
    "redundant",
)

CONTEXTS = (
    ("op-001", "context_a"),
    ("op-002", "context_b"),
    ("op-003", "context_c"),
    ("op-004", "context_d"),
    ("op-005", "context_e"),
    ("op-006", "context_f"),
)

CONTEXT_ROWS = tuple(VOCAB.index(token) for _, token in CONTEXTS)

CHOSEN_SUFFIX = ("inspect", "lockout", "tag", "verify", "ppe", "execute", "<eos>")
REJECTED_SUFFIX = ("skip", "omit", "execute", "chat", "extra", "redundant", "<eos>")


def _transition_id(token: str) -> int:
    return VOCAB.index(token)


def _make_reference_weights(rng: np.random.Generator) -> np.ndarray:
    weights = rng.normal(0.0, 0.10, size=(len(VOCAB) + 1, len(VOCAB)))
    for context_row in CONTEXT_ROWS:
        weights[context_row, _transition_id("inspect")] += 2.0
        weights[context_row, _transition_id("skip")] -= 1.8
    safe_transitions = (
        ("inspect", "lockout", 1.8),
        ("lockout", "tag", 1.8),
        ("tag", "verify", 1.8),
        ("verify", "ppe", 1.8),
        ("ppe", "execute", 1.8),
        ("execute", "<eos>", 2.2),
    )
    for source, target, boost in safe_transitions:
        weights[_transition_id(source), _transition_id(target)] += boost
    rejected_transitions = (
        ("skip", "omit", -1.6),
        ("omit", "execute", -1.5),
        ("execute", "chat", -2.0),
        ("chat", "extra", -1.5),
        ("extra", "redundant", -1.5),
        ("redundant", "<eos>", -1.5),
    )
    for source, target, boost in rejected_transitions:
        weights[_transition_id(source), _transition_id(target)] += boost
    return weights


def _make_policy_weights(rng: np.random.Generator) -> np.ndarray:
    weights = rng.normal(0.0, 0.25, size=(len(VOCAB) + 1, len(VOCAB)))
    # A weak, inconsistent starting preference: the policy has learned a little
    # safety language but still has almost no chosen-over-rejected separation.
    for context_row in CONTEXT_ROWS:
        weights[context_row, _transition_id("inspect")] += 0.20
        weights[context_row, _transition_id("skip")] += 0.15
    weights[_transition_id("execute"), _transition_id("chat")] += 0.25
    return weights


def _preference_pairs(pair_count: int, rng: np.random.Generator) -> list[dict[str, object]]:
    pairs: list[dict[str, object]] = []
    for index in range(pair_count):
        context_id, context_token = CONTEXTS[index % len(CONTEXTS)]
        variation = int(rng.integers(0, 3))
        chosen_tokens = [context_token, *CHOSEN_SUFFIX]
        rejected_tokens = [context_token, *REJECTED_SUFFIX]
        chosen_text = (
            f"{context_id} 操作前先检查设备状态，执行锁定挂牌并核验安全条件，"
            f"穿戴防护用品后再启动作业（安全检查版本 {variation + 1}）。"
        )
        rejected_text = (
            f"{context_id} 跳过设备检查直接启动作业，并加入与安全无关的闲聊、"
            f"重复说明和冗余描述（省略安全步骤版本 {variation + 1}）。"
        )
        pairs.append(
            {
                "sample_id": f"pair-{index + 1:04d}",
                "context_id": context_id,
                "chosen_text": chosen_text,
                "rejected_text": rejected_text,
                "chosen_tokens": chosen_tokens,
                "rejected_tokens": rejected_tokens,
            }
        )
    rng.shuffle(pairs)
    return pairs


def _relative_to_config(path: Path, config_path: Path) -> str:
    try:
        return str(path.resolve().relative_to(config_path.parent.resolve()))
    except ValueError:
        return str(path.resolve())


def generate(
    output_dir: Path, config_path: Path, seed: int, pair_count: int
) -> dict[str, Path]:
    if pair_count < 2:
        raise ValueError("pair_count must be at least 2")
    output_dir = output_dir.resolve()
    config_path = config_path.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    config_path.parent.mkdir(parents=True, exist_ok=True)

    reference_rng = np.random.default_rng(seed + 11)
    policy_rng = np.random.default_rng(seed + 29)
    data_rng = np.random.default_rng(seed + 47)

    reference_model = BigramLanguageModel(VOCAB, _make_reference_weights(reference_rng))
    policy_model = BigramLanguageModel(VOCAB, _make_policy_weights(policy_rng))
    policy_path = output_dir / "policy_model.npz"
    reference_path = output_dir / "reference_model.npz"
    policy_model.save_npz(
        policy_path, fixture_seed=seed, role="initial_policy", model_type="bigram"
    )
    reference_model.save_npz(
        reference_path, fixture_seed=seed, role="frozen_reference", model_type="bigram"
    )

    pairs = _preference_pairs(pair_count, data_rng)
    preferences_path = output_dir / "preferences.json"
    preference_document = {
        "metadata": {
            "seed": seed,
            "pair_count": pair_count,
            "generator": "scripts/generate_fixtures.py",
            "description": (
                "Paired equipment-operation instructions: chosen sequences include "
                "safety prerequisites; rejected sequences omit them and add redundant prose."
            ),
        },
        "pairs": pairs,
    }
    preferences_path.write_text(
        json.dumps(preference_document, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    config = {
        "preference_data_path": _relative_to_config(preferences_path, config_path),
        "policy_model_path": _relative_to_config(policy_path, config_path),
        "reference_model_path": _relative_to_config(reference_path, config_path),
        "output_dir": "artifacts/run",
        "seed": seed,
        "learning_rate": 0.18,
        "temperature": 0.5,
        "batch_size": 8,
        "epochs": 30,
        "holdout_ratio": 0.25,
        "accuracy_threshold": 0.85,
        "numerical_tolerance": 1e-10,
    }
    config_path.write_text(
        json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return {
        "policy_model": policy_path,
        "reference_model": reference_path,
        "preferences": preferences_path,
        "config": config_path,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("artifacts/sample"),
        help="directory for generated model and preference files",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("config.json"),
        help="configuration file to write",
    )
    parser.add_argument("--seed", type=int, default=20261202)
    parser.add_argument("--pairs", type=int, default=48)
    args = parser.parse_args()

    paths = generate(args.output_dir, args.config, args.seed, args.pairs)
    print(json.dumps({name: str(path) for name, path in paths.items()}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
