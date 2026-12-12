from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import RunConfig
from .errors import InputContractError


@dataclass(frozen=True)
class InputBundle:
    root: Path
    corpus: Path
    new_words: Path
    base_vocab: Path
    base_model: Path
    split: Path | None
    model_config: Path | None
    tokenizer: Path | None
    manifest: Path | None

    def hashes(self) -> dict[str, str]:
        from .resources import file_sha256

        paths = {
            "corpus": self.corpus,
            "new_words": self.new_words,
            "base_vocab": self.base_vocab,
            "base_model": self.base_model,
        }
        if self.split is not None:
            paths["split"] = self.split
        if self.model_config is not None:
            paths["model_config"] = self.model_config
        if self.tokenizer is not None:
            paths["tokenizer"] = self.tokenizer
        return {name: file_sha256(path) for name, path in paths.items()}


def _find_existing(root: Path, names: list[str], patterns: list[str], max_depth: int = 3) -> Path | None:
    for name in names:
        candidate = root / name
        if candidate.is_file():
            return candidate
    search_roots = [root]
    for child in ("data", "inputs", "input", "corpus", "数据", "data/field_lm"):
        candidate = root / child
        if candidate.is_dir():
            search_roots.append(candidate)
    for search_root in search_roots:
        for pattern in patterns:
            matches = sorted(path for path in search_root.rglob(pattern) if path.is_file())
            if matches:
                return matches[0]
    return None


def discover_inputs(data_dir: str | Path) -> InputBundle:
    root = Path(data_dir).resolve()
    if not root.exists():
        raise InputContractError(f"input directory does not exist: {root}")

    manifest_path = root / "data_manifest.json"
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        paths = manifest.get("paths", {}) if isinstance(manifest, dict) else {}

        def resolve(key: str, default_names: list[str], patterns: list[str]) -> Path | None:
            value = paths.get(key)
            if value:
                candidate = Path(value)
                if not candidate.is_absolute():
                    candidate = root / candidate
                if candidate.is_file():
                    return candidate
            return _find_existing(root, default_names, patterns)

        corpus = resolve("corpus", ["corpus.jsonl", "corpus.json", "transcripts.jsonl", "sentence_pairs.jsonl"], ["corpus*.jsonl", "*corpus*.json*", "*pairs*.jsonl", "*.jsonl"])
        new_words = resolve("new_words", ["new_words.json", "new_words.csv", "new_words.jsonl", "oral_words.json"], ["*new*word*.json*", "*oral*word*.json*", "*口语词*.json*", "new_words.*"])
        base_vocab = resolve("base_vocab", ["base_vocab.json", "vocab.json", "base_vocab.txt", "vocab.txt"], ["*vocab*.json", "*vocab*.txt", "tokenizer/vocab.json"])
        base_model = resolve("base_model", ["base_model.pt", "base_lm.pt", "model.pt", "base_weights.pt"], ["*base*model*.pt", "*base*lm*.pt", "*.pt", "*.safetensors"])
        split = resolve("split", ["split.json", "holdout.json", "split.txt", "holdout_ids.txt"], ["*split*.json", "*holdout*.json*", "*split*.txt", "*留出*.json*"])
        model_config = resolve("model_config", ["model_config.json", "config.json"], ["*model*config*.json", "config.json"])
        tokenizer = resolve("tokenizer", ["tokenizer.json", "tokenizer.pt"], ["tokenizer.json", "*tokenizer*.json"])
    else:
        corpus = _find_existing(
            root,
            ["corpus.jsonl", "corpus.json", "transcripts.jsonl", "sentence_pairs.jsonl", "corpus.tsv", "corpus.csv"],
            ["corpus*.jsonl", "*corpus*.json", "*pairs*.jsonl", "*transcript*.jsonl", "*.jsonl"],
        )
        new_words = _find_existing(
            root,
            ["new_words.json", "new_words.csv", "new_words.jsonl", "oral_words.json", "new_vocab.json"],
            ["*new*word*.json*", "*oral*word*.json*", "*口语词*", "new_words.*"],
        )
        base_vocab = _find_existing(
            root,
            ["base_vocab.json", "vocab.json", "base_vocab.txt", "vocab.txt", "tokenizer.vocab.json"],
            ["*vocab*.json", "*vocab*.txt", "tokenizer/vocab.json"],
        )
        base_model = _find_existing(
            root,
            ["base_model.pt", "base_lm.pt", "model.pt", "base_weights.pt", "pytorch_model.bin"],
            ["*base*model*.pt", "*base*lm*.pt", "*base*weight*.pt", "*.pt", "*.safetensors"],
        )
        split = _find_existing(
            root,
            ["split.json", "holdout.json", "split.txt", "holdout_ids.txt", "train_test_split.json"],
            ["*split*.json", "*holdout*.json*", "*split*.txt", "*holdout*.txt", "*划分*.json*"],
        )
        model_config = _find_existing(root, ["model_config.json", "config.json"], ["*model*config*.json", "config.json"])
        tokenizer = _find_existing(root, ["tokenizer.json"], ["tokenizer.json", "*tokenizer*.json"])

    missing = [
        name for name, value in (("corpus", corpus), ("new_words", new_words), ("base_vocab", base_vocab), ("base_model", base_model))
        if value is None
    ]
    if missing:
        raise InputContractError(
            f"missing required input(s) under {root}: {', '.join(missing)}. "
            "Expected corpus, new word list, base vocabulary and base model; split/config are optional but recommended."
        )
    return InputBundle(root, corpus, new_words, base_vocab, base_model, split, model_config, tokenizer, manifest_path)


def load_runtime_config(bundle: InputBundle, output_dir: Path, cli_config: RunConfig | None = None) -> RunConfig:
    if cli_config is not None:
        config = cli_config
    elif bundle.model_config is not None:
        config = RunConfig.from_json(bundle.model_config)
    else:
        config = RunConfig()
    split_id = config.split_id
    if bundle.split is not None:
        try:
            split_data = json.loads(bundle.split.read_text(encoding="utf-8"))
            if isinstance(split_data, dict) and split_data.get("split_id"):
                split_id = str(split_data["split_id"])
        except (json.JSONDecodeError, OSError):
            split_id = bundle.split.stem
    import dataclasses

    return dataclasses.replace(config, split_id=split_id)
