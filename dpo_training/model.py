"""A deterministic, trainable bigram language model implemented with NumPy."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np


def _softmax(row: np.ndarray) -> np.ndarray:
    shifted = row - np.max(row)
    exp_values = np.exp(shifted)
    return exp_values / np.sum(exp_values)


def _json_array(value: Any, field_name: str) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} is not JSON serializable: {exc}") from None


@dataclass
class BigramLanguageModel:
    """Token log-probabilities from a trainable next-token logits matrix.

    Rows 0..V-1 correspond to previous vocabulary tokens.  Row V is the
    beginning-of-sequence context.  The matrix shape is therefore `(V + 1, V)`.
    A sequence may omit BOS; it is prepended automatically.  If a sequence
    starts with the explicit BOS id, that id is not scored again.
    """

    vocab: tuple[str, ...]
    weights: np.ndarray
    token_to_id: dict[str, int] = field(init=False)
    bos_id: int = field(init=False)

    def __post_init__(self) -> None:
        if not self.vocab:
            raise ValueError("model vocabulary cannot be empty")
        if len(set(self.vocab)) != len(self.vocab):
            raise ValueError("model vocabulary contains duplicate tokens")
        self.vocab = tuple(str(token) for token in self.vocab)
        self.token_to_id = {token: index for index, token in enumerate(self.vocab)}
        self.bos_id = len(self.vocab)
        self.weights = np.asarray(self.weights, dtype=np.float64)
        expected_shape = (len(self.vocab) + 1, len(self.vocab))
        if self.weights.shape != expected_shape:
            raise ValueError(
                f"model weights must have shape {expected_shape}, got {self.weights.shape}"
            )
        if not np.all(np.isfinite(self.weights)):
            raise ValueError("model weights contain non-finite values")

    @property
    def vocab_size(self) -> int:
        return len(self.vocab)

    def copy(self) -> "BigramLanguageModel":
        return BigramLanguageModel(self.vocab, self.weights.copy())

    def token_ids(self, tokens: Sequence[int | str]) -> tuple[int, ...]:
        ids: list[int] = []
        for token in tokens:
            if isinstance(token, bool):
                raise ValueError(f"invalid token value: {token!r}")
            if isinstance(token, (int, np.integer)):
                token_id = int(token)
                if token_id < 0 or token_id >= self.vocab_size:
                    raise ValueError(f"token id {token_id} is outside vocabulary")
            elif isinstance(token, str):
                if token == "<bos>":
                    token_id = self.bos_id
                else:
                    try:
                        token_id = self.token_to_id[token]
                    except KeyError:
                        raise ValueError(f"token {token!r} is not in the model vocabulary") from None
            else:
                raise ValueError(f"token must be an integer id or string, got {type(token).__name__}")
            ids.append(token_id)
        if not ids:
            raise ValueError("token sequence cannot be empty")
        if ids[0] == self.bos_id:
            ids = ids[1:]
            if not ids:
                raise ValueError("token sequence contains BOS but no scored tokens")
        if self.bos_id in ids:
            raise ValueError("BOS is only allowed as the first token")
        return tuple(ids)

    @staticmethod
    def _transitions(sequence: tuple[int, ...], bos_id: int) -> Iterable[tuple[int, int]]:
        previous = bos_id
        for token_id in sequence:
            yield previous, token_id
            previous = token_id

    def sequence_logprob(self, sequence: Sequence[int | str]) -> float:
        token_ids = self.token_ids(sequence)
        total = 0.0
        for previous, token_id in self._transitions(token_ids, self.bos_id):
            row = self.weights[previous]
            row_max = float(np.max(row))
            log_normalizer = row_max + float(
                np.log(np.sum(np.exp(row - row_max)))
            )
            total += float(row[token_id]) - log_normalizer
        return float(total)

    def sequence_logprob_and_gradient(
        self, sequence: Sequence[int | str], coefficient: float
    ) -> tuple[float, np.ndarray]:
        """Return log probability and `coefficient * d(logp)/d(weights)`."""

        token_ids = self.token_ids(sequence)
        gradient = np.zeros_like(self.weights)
        total = 0.0
        for previous, token_id in self._transitions(token_ids, self.bos_id):
            row = self.weights[previous]
            probabilities = _softmax(row)
            total += float(np.log(probabilities[token_id]))
            gradient[previous, token_id] += coefficient
            gradient[previous, :] -= coefficient * probabilities
        return float(total), gradient

    def checksum(self) -> str:
        payload = np.ascontiguousarray(self.weights, dtype="<f8").tobytes()
        return hashlib.sha256(payload).hexdigest()

    def save_npz(self, path: str | Path, **metadata: Any) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload: dict[str, np.ndarray] = {
            "weights": self.weights,
            "vocab_json": np.array(_json_array(list(self.vocab), "vocab")),
            "token_to_id_json": np.array(_json_array(self.token_to_id, "token_to_id")),
            "bos_id": np.array(self.bos_id, dtype=np.int64),
            "model_type": np.array("bigram"),
        }
        for key, value in metadata.items():
            if isinstance(value, (bool, np.bool_)):
                payload[key] = np.array(bool(value))
            elif isinstance(value, (int, np.integer)):
                payload[key] = np.array(int(value), dtype=np.int64)
            elif isinstance(value, (float, np.floating)):
                payload[key] = np.array(float(value), dtype=np.float64)
            elif isinstance(value, str):
                payload[key] = np.array(value)
            else:
                payload[key] = np.array(_json_array(value, key))
        with path.open("wb") as handle:
            np.savez_compressed(handle, **payload)
        return path

    @classmethod
    def load_npz(cls, path: str | Path) -> "BigramLanguageModel":
        path = Path(path)
        try:
            archive = np.load(path, allow_pickle=False)
        except (OSError, ValueError) as exc:
            raise ValueError(f"cannot load model file {path}: {exc}") from None

        try:
            weights = np.asarray(archive["weights"], dtype=np.float64)
            if "vocab_json" in archive:
                vocab = json.loads(str(archive["vocab_json"].item()))
            elif "vocab" in archive:
                vocab = [str(item) for item in archive["vocab"].tolist()]
            else:
                raise ValueError("model archive does not contain 'vocab_json' or 'vocab'")

            if "token_to_id_json" in archive:
                token_to_id = json.loads(str(archive["token_to_id_json"].item()))
                if not isinstance(token_to_id, dict):
                    raise ValueError("token_to_id_json must encode an object")
            else:
                token_to_id = {token: index for index, token in enumerate(vocab)}

            if "bos_id" in archive:
                bos_id = int(archive["bos_id"].item())
            else:
                bos_id = len(vocab)
        finally:
            archive.close()

        if not isinstance(vocab, list) or not all(isinstance(token, str) for token in vocab):
            raise ValueError("model vocabulary must be a JSON list of strings")
        if bos_id != len(vocab):
            raise ValueError(
                f"model bos_id must equal vocabulary size ({len(vocab)}), got {bos_id}"
            )
        if token_to_id != {token: index for index, token in enumerate(vocab)}:
            raise ValueError("model token_to_id mapping does not match its vocabulary")
        return cls(tuple(vocab), weights)

    @classmethod
    def load_json(cls, path: str | Path) -> "BigramLanguageModel":
        path = Path(path)
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"cannot load JSON model file {path}: {exc}") from None
        if not isinstance(raw, dict):
            raise ValueError("JSON model root must be an object")
        vocab = raw.get("vocab")
        weights = raw.get("weights")
        if not isinstance(vocab, list) or not isinstance(weights, list):
            raise ValueError("JSON model requires 'vocab' and 'weights'")
        return cls(tuple(vocab), np.asarray(weights, dtype=np.float64))

    @classmethod
    def load(cls, path: str | Path) -> "BigramLanguageModel":
        path = Path(path)
        suffix = path.suffix.lower()
        if suffix == ".npz":
            return cls.load_npz(path)
        if suffix == ".json":
            return cls.load_json(path)
        try:
            return cls.load_npz(path)
        except ValueError:
            return cls.load_json(path)


def save_checkpoint(
    path: str | Path,
    model: BigramLanguageModel,
    *,
    epochs: int,
    completed_epochs: int,
    learning_rate: float,
    temperature: float,
    seed: int,
    status: str,
    extra_metadata: dict[str, Any] | None = None,
) -> Path:
    """Persist model parameters together with all reproducibility metadata."""

    metadata: dict[str, Any] = {
        "checkpoint_version": 1,
        "epochs": int(epochs),
        "completed_epochs": int(completed_epochs),
        "learning_rate": float(learning_rate),
        "temperature": float(temperature),
        "beta": float(temperature),
        "seed": int(seed),
        "status": str(status),
        "reference_frozen": True,
    }
    if extra_metadata:
        metadata.update(extra_metadata)
    return model.save_npz(path, **metadata)


def load_checkpoint(
    path: str | Path,
) -> tuple[BigramLanguageModel, dict[str, Any]]:
    """Load a checkpoint created by :func:`save_checkpoint`."""

    path = Path(path)
    try:
        archive = np.load(path, allow_pickle=False)
    except (OSError, ValueError) as exc:
        raise ValueError(f"cannot load checkpoint {path}: {exc}") from None
    metadata_keys = (
        "beta",
        "checkpoint_version",
        "completed_epochs",
        "epochs",
        "learning_rate",
        "reference_frozen",
        "seed",
        "status",
        "temperature",
    )
    metadata: dict[str, Any] = {}
    try:
        for key in metadata_keys:
            if key not in archive:
                continue
            value = archive[key].item()
            metadata[key] = value
    finally:
        archive.close()
    return BigramLanguageModel.load_npz(path), metadata
