"""Build the local buoy workbench materials.

Creates:
  artifacts/base/{config.json,model.safetensors}
  artifacts/adapters/{sea_state,sensor,repair}/...
  artifacts/data/{vocab.txt,buoy_samples.db}
  artifacts/platform/merge_log.json
  artifacts/training/{train.jsonl,cal.jsonl}

Only this build step uses PyTorch.  The merge/evaluation path uses NumPy.
"""

from __future__ import annotations

import argparse
import copy
import json
import math
import os
import random
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, Mapping, Sequence

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from buoy_merge.data import (  # noqa: E402
    LABEL_TO_INT,
    REPAIR_LABELS,
    SEA_LABELS,
    SENSOR_LABELS,
    TASKS,
)
from buoy_merge.io_utils import save_tensors, write_json  # noqa: E402
from buoy_merge.model_np import ModelConfig, base_parameter_names  # noqa: E402

try:
    import torch
    import torch.nn as nn
    import torch.nn.functional as F
except Exception as exc:  # pragma: no cover - only build-time
    raise SystemExit(f"PyTorch is required to build the local materials: {exc}")


HIDDEN = 64
LAYERS = 4
HEADS = 4
INTERMEDIATE = 128
MAX_LEN = 128
EVAL_N = 600
TRAIN_N = 1800
CAL_N = 300
ADAPTER_EXPORT_MAX = 9.0e-4


# ---------------------------------------------------------------------------
# Text / label generation
# ---------------------------------------------------------------------------


SPECIAL = ["[PAD]", "[UNK]", "[CLS]"]
DIGITS = [str(i) for i in range(10)] + [".", "minus", "plus"]
UNITS = ["m", "s", "kn", "hpa", "deg", "%", "m/s", "km/h", "degc", "ft"]
KEYS = [
    "buoy", "obs", "wave", "wind", "period", "sensor", "status", "checksum",
    "unit", "payload", "field", "value", "channel", "telemetry", "diagnostic",
    "review", "log", "record", "sea", "state", "anomaly", "normal", "drift",
    "stuck", "spike", "dropout", "out_of_range", "ok", "bad", "valid",
    "corrupt", "truncated", "missing", "none", "unit_normalize", "digit_correct",
    "checksum_recompute", "field_drop", "calm", "slight", "moderate", "rough",
    "unit_issue", "digit_issue", "yes", "no", "station", "north", "south",
]
FILLER = [
    "telemetry", "window", "sample", "station", "routine", "check", "payload",
    "frame", "header", "tail", "crc", "byte", "packet", "retry", "timing",
    "calibration", "maintenance", "operator", "note", "channel", "record",
    "diagnostic", "review", "stable", "nominal", "sequence", "counter",
    "buffer", "queue", "link", "radio", "beacon", "schedule", "interval",
]


def build_vocab() -> list[str]:
    tokens = list(SPECIAL) + DIGITS + UNITS + KEYS + FILLER
    seen: set[str] = set()
    result: list[str] = []
    for token in tokens:
        if token not in seen:
            seen.add(token)
            result.append(token)
    return result


def _filler(rng: random.Random, n_words: int) -> str:
    words = []
    for _ in range(n_words):
        if rng.random() < 0.18:
            words.append(f"{rng.randint(0, 99)}")
        elif rng.random() < 0.10:
            words.append(rng.choice(["m", "s", "kn", "hpa", "deg", "%"]))
        else:
            words.append(rng.choice(FILLER))
    return " ".join(words)


@dataclass
class GeneratedRecord:
    sample_id: str
    source_id: str
    observed_at: str
    text: str
    style: str
    labels: Dict[str, str]
    gold_conflict_type: str | None
    gold_verdict: str


def _sea_values(cls: int, rng: random.Random) -> tuple[float, int, int]:
    ranges = [
        ((0.10, 0.45), (2, 8), (3, 8)),
        ((0.50, 1.20), (8, 14), (5, 10)),
        ((1.30, 2.40), (14, 21), (7, 12)),
        ((2.50, 5.50), (22, 35), (9, 16)),
    ]
    (wlo, whi), (nlo, nhi), (plo, phi) = ranges[cls]
    wave = round(rng.uniform(wlo, whi), 1)
    wind = rng.randint(nlo, nhi)
    period = rng.randint(plo, phi)
    return wave, wind, period


def _repair_label(checksum: str, unit: str, payload: str, digit_issue: bool) -> str:
    if checksum == "bad":
        return "checksum_recompute"
    if unit in {"ft", "km/h", "deg"}:
        return "unit_normalize"
    if payload in {"truncated", "corrupt"}:
        return "field_drop"
    if digit_issue:
        return "digit_correct"
    return "none"


def _gold_verdict(sea: int, sensor: str, repair: str) -> str:
    if sensor == "anomaly":
        return "inspect_sensor"
    if sea >= 3:
        return "alert_sea"
    if sea == 2:
        return "monitor_sea"
    if repair != "none":
        return "inspect_message"
    return "normal"


def _gold_conflict(sea: int, sensor: str) -> str | None:
    sea_risk = sea >= 2
    sensor_risk = sensor == "anomaly"
    if sea_risk == sensor_risk:
        return None
    if sensor_risk:
        return "calm_sea_sensor_anomaly"
    if sea >= 3:
        return "rough_sea_sensor_normal"
    return "moderate_sea_sensor_normal"


def generate_records(n: int, seed: int, split: str) -> list[GeneratedRecord]:
    rng = random.Random(seed)
    records: list[GeneratedRecord] = []
    sea_dist = [0.28, 0.32, 0.25, 0.15]
    anomaly_prob = {0: 0.15, 1: 0.18, 2: 0.68, 3: 0.72}
    for i in range(n):
        sea = rng.choices([0, 1, 2, 3], weights=sea_dist, k=1)[0]
        wave, wind, period = _sea_values(sea, rng)
        sensor = "anomaly" if rng.random() < anomaly_prob[sea] else "normal"
        sensor_status = (
            rng.choice(["drift", "stuck", "spike", "dropout", "out_of_range"])
            if sensor == "anomaly"
            else "ok"
        )
        checksum = "bad" if rng.random() < 0.16 else "ok"
        unit = rng.choice(["m/s", "m/s", "m/s", "m/s", "ft", "km/h", "deg"])
        payload = "valid"
        if rng.random() < 0.12:
            payload = rng.choice(["truncated", "corrupt"])
        digit_issue = rng.random() < 0.12
        repair = _repair_label(checksum, unit, payload, digit_issue)

        buoy_id = rng.randint(1, 24)
        obs_index = rng.randint(1, 9999)
        date = f"2026-{rng.randint(1, 11):02d}-{rng.randint(1, 28):02d}"
        timestamp = (
            f"{date}T{rng.randint(0, 23):02d}:{rng.randint(0, 59):02d}:"
            f"{rng.randint(0, 59):02d}Z"
        )
        sample_id = f"BUOY-{buoy_id:02d}-{date.replace('-', '')}-{obs_index:04d}-{split[:3]}"
        source_id = f"buoy={buoy_id:02d}/station=NB{rng.randint(1, 9)}/file=obs_{date}.log"

        # Style is independent of the labels but deliberately spans the
        # short/long range described by the platform.
        style_roll = rng.random()
        if style_roll < 0.38:
            style = "short"
            extra = ""
        elif style_roll < 0.72:
            style = "medium"
            extra = _filler(rng, rng.randint(18, 55))
        else:
            style = "long"
            extra = _filler(rng, rng.randint(120, 260))

        core = (
            f"buoy {buoy_id} obs {obs_index} wave {wave:.1f} m wind {wind} kn "
            f"period {period} s sensor {sensor_status} checksum {checksum} "
            f"unit {unit} payload {payload} field "
            f"{'wave' if rng.random() < 0.5 else 'wind'} "
            f"digit_issue {'yes' if digit_issue else 'no'} "
            f"unit_issue {'yes' if unit in {'ft', 'km/h', 'deg'} else 'no'}"
        )
        text = core if not extra else f"{core} {extra}"

        labels: Dict[str, str] = {}
        if rng.random() >= 0.08:
            labels["sea_state"] = SEA_LABELS[sea]
        if rng.random() >= 0.16:
            labels["sensor"] = SENSOR_LABELS[0 if sensor == "normal" else 1]
        if rng.random() >= 0.25:
            labels["repair"] = repair

        conflict = _gold_conflict(sea, sensor)
        records.append(
            GeneratedRecord(
                sample_id=sample_id,
                source_id=source_id,
                observed_at=timestamp,
                text=text,
                style=style,
                labels=labels,
                gold_conflict_type=conflict,
                gold_verdict=_gold_verdict(sea, sensor, repair),
            )
        )
    return records


def encode_records(
    records: Sequence[GeneratedRecord],
    vocab: Mapping[str, int],
    max_len: int = MAX_LEN,
) -> tuple[np.ndarray, np.ndarray, Dict[str, np.ndarray]]:
    from buoy_merge.data import encode_text

    ids = []
    masks = []
    labels = {task: [] for task in TASKS}
    for record in records:
        token_ids, mask = encode_text(record.text, vocab, max_len)
        ids.append(token_ids)
        masks.append(mask)
        for task in TASKS:
            labels[task].append(LABEL_TO_INT[task].get(record.labels.get(task, ""), -1))
    return (
        np.stack(ids),
        np.stack(masks),
        {task: np.asarray(values, dtype=np.int64) for task, values in labels.items()},
    )


# ---------------------------------------------------------------------------
# PyTorch reference model
# ---------------------------------------------------------------------------


class LoRALinear(nn.Module):
    def __init__(self, in_features: int, out_features: int, use_lora: bool, rank: int, alpha: float):
        super().__init__()
        self.in_features = in_features
        self.out_features = out_features
        self.weight = nn.Parameter(torch.empty(out_features, in_features))
        self.bias = nn.Parameter(torch.empty(out_features))
        self.use_lora = use_lora
        self.rank = rank
        self.alpha = alpha
        self.scale = alpha / rank
        if use_lora:
            self.lora_A = nn.Parameter(torch.randn(rank, in_features) * 0.01)
            self.lora_B = nn.Parameter(torch.zeros(out_features, rank))
        else:
            self.register_parameter("lora_A", None)
            self.register_parameter("lora_B", None)
        self.reset_parameters()

    def reset_parameters(self) -> None:
        nn.init.kaiming_uniform_(self.weight, a=math.sqrt(5))
        bound = 1.0 / math.sqrt(self.in_features) if self.in_features else 0.0
        nn.init.uniform_(self.bias, -bound, bound)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        y = F.linear(x, self.weight, self.bias)
        if self.use_lora and self.lora_A is not None:
            y = y + (x @ self.lora_A.T @ self.lora_B.T) * self.scale
        return y


class TorchBlock(nn.Module):
    def __init__(
        self,
        hidden: int,
        intermediate: int,
        n_heads: int,
        use_lora: bool,
        rank: int,
        alpha: float,
    ):
        super().__init__()
        self.n_heads = n_heads
        self.head_dim = hidden // n_heads
        self.ln1 = nn.LayerNorm(hidden, eps=1e-5)
        self.q_proj = LoRALinear(hidden, hidden, use_lora, rank, alpha)
        self.k_proj = LoRALinear(hidden, hidden, use_lora, rank, alpha)
        self.v_proj = LoRALinear(hidden, hidden, use_lora, rank, alpha)
        self.o_proj = LoRALinear(hidden, hidden, use_lora, rank, alpha)
        self.ln2 = nn.LayerNorm(hidden, eps=1e-5)
        self.gate_proj = LoRALinear(hidden, intermediate, use_lora, rank, alpha)
        self.up_proj = LoRALinear(hidden, intermediate, use_lora, rank, alpha)
        self.down_proj = LoRALinear(intermediate, hidden, use_lora, rank, alpha)

    def forward(self, x: torch.Tensor, mask: torch.Tensor | None) -> torch.Tensor:
        batch, seq_len, hidden = x.shape
        h = self.ln1(x)
        q = self.q_proj(h).reshape(batch, seq_len, self.n_heads, self.head_dim).transpose(1, 2)
        k = self.k_proj(h).reshape(batch, seq_len, self.n_heads, self.head_dim).transpose(1, 2)
        v = self.v_proj(h).reshape(batch, seq_len, self.n_heads, self.head_dim).transpose(1, 2)
        scores = (q @ k.transpose(-1, -2)) / math.sqrt(self.head_dim)
        if mask is not None:
            scores = scores + (1.0 - mask[:, None, None, :].to(scores.dtype)) * -1e9
        probs = torch.softmax(scores, dim=-1)
        attn = (probs @ v).transpose(1, 2).reshape(batch, seq_len, hidden)
        x = x + self.o_proj(attn)
        h = self.ln2(x)
        x = x + self.down_proj(F.silu(self.gate_proj(h)) * self.up_proj(h))
        return x


class TinyBuoyTorch(nn.Module):
    def __init__(
        self,
        vocab_size: int,
        hidden: int = HIDDEN,
        layers: int = LAYERS,
        n_heads: int = HEADS,
        intermediate: int = INTERMEDIATE,
        max_len: int = MAX_LEN,
        lora_targets: Iterable[str] | None = None,
        rank: int = 8,
        alpha: float = 16.0,
    ):
        super().__init__()
        targets = set(lora_targets or ())
        self.hidden = hidden
        self.n_heads = n_heads
        self.max_len = max_len
        self.token_emb = nn.Embedding(vocab_size, hidden)
        self.pos_emb = nn.Embedding(max_len, hidden)
        self.blocks = nn.ModuleList(
            [
                TorchBlock(
                    hidden,
                    intermediate,
                    n_heads,
                    use_lora=f"blocks.{i}.q_proj" in targets
                    or f"blocks.{i}.k_proj" in targets
                    or f"blocks.{i}.v_proj" in targets
                    or f"blocks.{i}.o_proj" in targets
                    or f"blocks.{i}.gate_proj" in targets
                    or f"blocks.{i}.up_proj" in targets
                    or f"blocks.{i}.down_proj" in targets,
                    rank=rank,
                    alpha=alpha,
                )
                for i in range(layers)
            ]
        )
        self.ln_f = nn.LayerNorm(hidden, eps=1e-5)
        self.head = nn.ModuleDict(
            {
                "sea_state": LoRALinear(hidden, len(SEA_LABELS), "head.sea_state.weight" in targets, rank, alpha),
                "sensor": LoRALinear(hidden, len(SENSOR_LABELS), "head.sensor.weight" in targets, rank, alpha),
                "repair": LoRALinear(hidden, len(REPAIR_LABELS), "head.repair.weight" in targets, rank, alpha),
            }
        )
        # Disable LoRA on modules not listed in the target set even though the
        # block-level use_lora flag is shared by its seven projections.
        for i, block in enumerate(self.blocks):
            for name in ("q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"):
                module = getattr(block, name)
                if f"blocks.{i}.{name}" not in targets and module.lora_A is not None:
                    module.use_lora = False
        for task, module in self.head.items():
            if f"head.{task}.weight" not in targets and module.lora_A is not None:
                module.use_lora = False
        nn.init.normal_(self.token_emb.weight, std=0.02)
        nn.init.normal_(self.pos_emb.weight, std=0.02)

    def forward_hidden(self, input_ids: torch.Tensor, attention_mask: torch.Tensor) -> torch.Tensor:
        mask = attention_mask.to(torch.float32)
        if input_ids.shape[1] > self.max_len:
            input_ids = input_ids[:, : self.max_len]
            mask = mask[:, : self.max_len]
        positions = torch.arange(input_ids.shape[1], device=input_ids.device).unsqueeze(0)
        x = self.token_emb(input_ids) + self.pos_emb(positions)
        for block in self.blocks:
            x = block(x, mask)
        x = self.ln_f(x)
        denom = mask.sum(dim=1, keepdim=True).clamp_min(1.0)
        return (x * mask[:, :, None]).sum(dim=1) / denom

    def logits(self, pooled: torch.Tensor, task: str) -> torch.Tensor:
        return self.head[task](pooled)

    def base_state(self) -> Dict[str, np.ndarray]:
        result: Dict[str, np.ndarray] = {}
        for key, value in self.state_dict().items():
            if key.endswith(".lora_A") or key.endswith(".lora_B"):
                continue
            result[key] = value.detach().cpu().numpy().astype(np.float32)
        return result

    def lora_parameters(self) -> list[nn.Parameter]:
        params = []
        for module in self.modules():
            if isinstance(module, LoRALinear) and module.use_lora:
                if module.lora_A is not None:
                    params.extend([module.lora_A, module.lora_B])
        return params


def load_base_into_model(
    base_weights: Mapping[str, np.ndarray],
    vocab_size: int,
    lora_targets: Iterable[str] | None = None,
    rank: int = 8,
    alpha: float = 16.0,
) -> TinyBuoyTorch:
    model = TinyBuoyTorch(
        vocab_size=vocab_size,
        lora_targets=lora_targets,
        rank=rank,
        alpha=alpha,
    )
    state = model.state_dict()
    for key, value in base_weights.items():
        if key in state:
            state[key] = torch.from_numpy(np.asarray(value, dtype=np.float32))
    model.load_state_dict(state, strict=True)
    return model


def to_torch_batch(
    input_ids: np.ndarray,
    attention_mask: np.ndarray,
    label_map: Mapping[str, np.ndarray],
    indices: np.ndarray,
) -> tuple[torch.Tensor, torch.Tensor, Dict[str, torch.Tensor]]:
    ids = torch.from_numpy(input_ids[indices].astype(np.int64))
    mask = torch.from_numpy(attention_mask[indices].astype(np.float32))
    labels = {task: torch.from_numpy(values[indices].astype(np.int64)) for task, values in label_map.items()}
    return ids, mask, labels


def evaluate_cal(
    model: TinyBuoyTorch,
    input_ids: np.ndarray,
    attention_mask: np.ndarray,
    labels: Mapping[str, np.ndarray],
    batch_size: int = 64,
) -> Dict[str, float]:
    model.eval()
    correct = {task: 0 for task in TASKS}
    total = {task: 0 for task in TASKS}
    with torch.no_grad():
        for start in range(0, len(input_ids), batch_size):
            ids = torch.from_numpy(input_ids[start : start + batch_size].astype(np.int64))
            mask = torch.from_numpy(attention_mask[start : start + batch_size].astype(np.float32))
            pooled = model.forward_hidden(ids, mask)
            for task in TASKS:
                task_labels = labels[task][start : start + batch_size]
                valid = task_labels >= 0
                if valid.any():
                    logits = model.logits(pooled, task)
                    pred = logits.argmax(dim=-1).cpu().numpy()
                    correct[task] += int((pred[valid] == task_labels[valid]).sum())
                    total[task] += int(valid.sum())
    return {task: (correct[task] / total[task] if total[task] else 0.0) for task in TASKS}


def train_base(
    vocab_size: int,
    input_ids: np.ndarray,
    attention_mask: np.ndarray,
    labels: Mapping[str, np.ndarray],
    cal_data: tuple[np.ndarray, np.ndarray, Mapping[str, np.ndarray]],
    epochs: int,
    seed: int,
) -> TinyBuoyTorch:
    torch.manual_seed(seed)
    model = TinyBuoyTorch(vocab_size=vocab_size)
    optimizer = torch.optim.AdamW(model.parameters(), lr=2.0e-3, weight_decay=0.01)
    criterion = nn.CrossEntropyLoss(label_smoothing=0.02)
    rng = np.random.default_rng(seed)
    best_state = copy.deepcopy(model.state_dict())
    best_score = -1.0
    cal_ids, cal_mask, cal_labels = cal_data
    for epoch in range(epochs):
        model.train()
        order = rng.permutation(len(input_ids))
        running = 0.0
        steps = 0
        for start in range(0, len(order), 48):
            idx = order[start : start + 48]
            ids, mask, batch_labels = to_torch_batch(input_ids, attention_mask, labels, idx)
            pooled = model.forward_hidden(ids, mask)
            loss = torch.zeros((), dtype=torch.float32)
            for task in TASKS:
                valid = batch_labels[task] >= 0
                if valid.any():
                    loss = loss + criterion(model.logits(pooled, task)[valid], batch_labels[task][valid])
            optimizer.zero_grad()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
            running += float(loss.detach())
            steps += 1
        metrics = evaluate_cal(model, cal_ids, cal_mask, cal_labels)
        score = sum(metrics.values()) / len(metrics)
        print(
            f"[base] epoch {epoch + 1}/{epochs} loss={running / max(steps, 1):.4f} "
            f"cal={{{', '.join(f'{k}:{v:.4f}' for k, v in metrics.items())}}}"
        )
        if score > best_score:
            best_score = score
            best_state = copy.deepcopy(model.state_dict())
    model.load_state_dict(best_state)
    model.eval()
    return model


def train_adapter(
    base_weights: Mapping[str, np.ndarray],
    vocab_size: int,
    task: str,
    targets: list[str],
    rank: int,
    alpha: float,
    train_data: tuple[np.ndarray, np.ndarray, Mapping[str, np.ndarray]],
    cal_data: tuple[np.ndarray, np.ndarray, Mapping[str, np.ndarray]],
    epochs: int,
    seed: int,
) -> tuple[Dict[str, np.ndarray], dict]:
    torch.manual_seed(seed)
    model = load_base_into_model(base_weights, vocab_size, targets, rank, alpha)
    for name, param in model.named_parameters():
        param.requires_grad = name.endswith("lora_A") or name.endswith("lora_B")
        if param.requires_grad and ".lora_" in name:
            # Only the requested target modules should remain trainable.
            module_path = name.rsplit(".lora_", 1)[0]
            allowed = module_path in targets
            if module_path.startswith("head."):
                allowed = f"{module_path}.weight" in targets
            param.requires_grad = allowed
    trainable = [p for p in model.parameters() if p.requires_grad]
    optimizer = torch.optim.AdamW(trainable, lr=8.0e-3, weight_decay=0.01)
    criterion = nn.CrossEntropyLoss()
    rng = np.random.default_rng(seed)
    input_ids, attention_mask, label_map = train_data
    task_labels = label_map[task]
    valid_idx = np.flatnonzero(task_labels >= 0)
    best_state = None
    best_acc = -1.0
    cal_ids, cal_mask, cal_labels = cal_data
    for epoch in range(epochs):
        model.train()
        order = rng.permutation(valid_idx)
        running = 0.0
        steps = 0
        for start in range(0, len(order), 32):
            idx = order[start : start + 32]
            ids, mask, batch_labels = to_torch_batch(input_ids, attention_mask, label_map, idx)
            pooled = model.forward_hidden(ids, mask)
            loss = criterion(model.logits(pooled, task), batch_labels[task])
            optimizer.zero_grad()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(trainable, 1.0)
            optimizer.step()
            running += float(loss.detach())
            steps += 1
        metrics = evaluate_cal(model, cal_ids, cal_mask, cal_labels)
        acc = metrics[task]
        print(f"[adapter:{task}] epoch {epoch + 1}/{epochs} loss={running / max(steps, 1):.4f} cal_{task}={acc:.4f}")
        if acc > best_acc:
            best_acc = acc
            best_state = copy.deepcopy(model.state_dict())
    model.load_state_dict(best_state)
    model.eval()
    lora_tensors: Dict[str, np.ndarray] = {}
    state = model.state_dict()
    for target in targets:
        module_path = target[: -len(".weight")] if target.startswith("head.") and target.endswith(".weight") else target
        for suffix in ("lora_A", "lora_B"):
            source_key = f"{module_path}.{suffix}"
            if source_key not in state:
                raise KeyError(f"adapter export missing {source_key} for target {target}")
            lora_tensors[f"{target}.{suffix}"] = state[source_key].detach().cpu().numpy().astype(np.float32)
    # Export amplitude is deliberately modest so a single adapter baseline stays
    # close to the base model; the merge path applies its own calibrated budget.
    global_max = 0.0
    for module in targets:
        a = lora_tensors[f"{module}.lora_A"].astype(np.float64)
        b = lora_tensors[f"{module}.lora_B"].astype(np.float64)
        delta = (b @ a) * (alpha / rank)
        global_max = max(global_max, float(np.max(np.abs(delta))))
    if global_max <= 0:
        raise RuntimeError(f"adapter {task} trained to an all-zero delta")
    scale = ADAPTER_EXPORT_MAX / global_max
    for module in targets:
        lora_tensors[f"{module}.lora_B"] = (
            lora_tensors[f"{module}.lora_B"].astype(np.float64) * scale
        ).astype(np.float32)
    return lora_tensors, {"cal_accuracy": best_acc, "export_scale": scale, "trained_max_delta": global_max}


# ---------------------------------------------------------------------------
# Artifact writing
# ---------------------------------------------------------------------------


def write_db(path: Path, records: Sequence[GeneratedRecord]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(
            """
            CREATE TABLE samples (
                sample_id TEXT PRIMARY KEY,
                source_id TEXT NOT NULL,
                observed_at TEXT NOT NULL,
                text TEXT NOT NULL,
                text_style TEXT NOT NULL,
                split TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE labels (
                sample_id TEXT NOT NULL,
                task TEXT NOT NULL,
                label TEXT,
                PRIMARY KEY (sample_id, task),
                FOREIGN KEY (sample_id) REFERENCES samples(sample_id)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE adjudication (
                sample_id TEXT PRIMARY KEY,
                gold_conflict_type TEXT,
                gold_verdict TEXT NOT NULL,
                FOREIGN KEY (sample_id) REFERENCES samples(sample_id)
            )
            """
        )
        for record in records:
            conn.execute(
                "INSERT INTO samples VALUES (?, ?, ?, ?, ?, ?)",
                (
                    record.sample_id,
                    record.source_id,
                    record.observed_at,
                    record.text,
                    record.style,
                    "eval",
                ),
            )
            for task in TASKS:
                conn.execute(
                    "INSERT INTO labels VALUES (?, ?, ?)",
                    (record.sample_id, task, record.labels.get(task)),
                )
            conn.execute(
                "INSERT INTO adjudication VALUES (?, ?, ?)",
                (record.sample_id, record.gold_conflict_type, record.gold_verdict),
            )
        conn.commit()
    finally:
        conn.close()


def write_jsonl(path: Path, records: Sequence[GeneratedRecord]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        for record in records:
            fh.write(
                json.dumps(
                    {
                        "sample_id": record.sample_id,
                        "source_id": record.source_id,
                        "observed_at": record.observed_at,
                        "text": record.text,
                        "style": record.style,
                        "labels": record.labels,
                        "gold_conflict_type": record.gold_conflict_type,
                        "gold_verdict": record.gold_verdict,
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=str(ROOT))
    parser.add_argument("--seed", type=int, default=20260311)
    parser.add_argument("--base-epochs", type=int, default=10)
    parser.add_argument("--adapter-epochs", type=int, default=4)
    args = parser.parse_args()
    root = Path(args.root)
    artifacts = root / "artifacts"
    artifacts.mkdir(parents=True, exist_ok=True)

    torch.set_num_threads(min(4, os.cpu_count() or 1))
    random.seed(args.seed)
    np.random.seed(args.seed)
    torch.manual_seed(args.seed)

    vocab_tokens = build_vocab()
    vocab = {token: i for i, token in enumerate(vocab_tokens)}
    data_dir = artifacts / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    with open(data_dir / "vocab.txt", "w", encoding="utf-8") as fh:
        for token in vocab_tokens:
            fh.write(token + "\n")

    print(f"vocab_size={len(vocab_tokens)}")
    train_records = generate_records(TRAIN_N, args.seed + 1, "train")
    cal_records = generate_records(CAL_N, args.seed + 2, "cal")
    eval_records = generate_records(EVAL_N, args.seed + 3, "eval")
    write_jsonl(artifacts / "training" / "train.jsonl", train_records)
    write_jsonl(artifacts / "training" / "cal.jsonl", cal_records)
    write_db(data_dir / "buoy_samples.db", eval_records)

    train_data = encode_records(train_records, vocab)
    cal_data = encode_records(cal_records, vocab)
    base_model = train_base(
        len(vocab_tokens),
        train_data[0],
        train_data[1],
        train_data[2],
        cal_data,
        epochs=args.base_epochs,
        seed=args.seed,
    )
    base_weights = base_model.base_state()
    config = ModelConfig(
        vocab_size=len(vocab_tokens),
        hidden_size=HIDDEN,
        num_hidden_layers=LAYERS,
        num_attention_heads=HEADS,
        intermediate_size=INTERMEDIATE,
        max_position_embeddings=MAX_LEN,
    )
    missing = [name for name in base_parameter_names(config) if name not in base_weights]
    if missing:
        raise RuntimeError(f"base export missing keys: {missing}")
    base_dir = artifacts / "base"
    save_tensors(base_dir / "model.safetensors", {name: base_weights[name] for name in base_parameter_names(config)})
    write_json(base_dir / "config.json", config.as_dict())
    print(f"base saved: {sum(v.size for v in base_weights.values())} parameters")

    adapter_specs = {
        "sea_state": {
            "rank": 8,
            "alpha": 16.0,
            "targets": [f"blocks.{i}.{name}" for i in range(LAYERS) for name in ("q_proj", "v_proj", "o_proj")]
            + ["blocks.0.up_proj", "head.sea_state.weight"],
        },
        "sensor": {
            "rank": 4,
            "alpha": 4.0,
            "targets": [f"blocks.{i}.{name}" for i in range(LAYERS) for name in ("q_proj", "k_proj")]
            + ["blocks.3.gate_proj", "head.sensor.weight"],
        },
        "repair": {
            "rank": 16,
            "alpha": 48.0,
            "targets": [f"blocks.{i}.{name}" for i in range(LAYERS) for name in ("q_proj", "o_proj", "down_proj")]
            + ["head.repair.weight"],
        },
    }
    adapter_dir = artifacts / "adapters"
    training_report: dict = {"base_config": config.as_dict(), "adapters": {}}
    cal_metrics = evaluate_cal(base_model, cal_data[0], cal_data[1], cal_data[2])
    training_report["base_cal_accuracy"] = cal_metrics
    for offset, (task, spec) in enumerate(adapter_specs.items()):
        print(f"training adapter {task} rank={spec['rank']} alpha={spec['alpha']} targets={len(spec['targets'])}")
        lora, info = train_adapter(
            base_weights,
            len(vocab_tokens),
            task,
            spec["targets"],
            spec["rank"],
            spec["alpha"],
            train_data,
            cal_data,
            epochs=args.adapter_epochs,
            seed=args.seed + 100 + offset,
        )
        out_dir = adapter_dir / task
        save_tensors(out_dir / "adapter_model.safetensors", lora)
        write_json(
            out_dir / "adapter_config.json",
            {
                "adapter_id": task,
                "task": task,
                "rank": spec["rank"],
                "alpha": spec["alpha"],
                "scaling": spec["alpha"] / spec["rank"],
                "target_modules": spec["targets"],
                "format": "lora",
            },
        )
        training_report["adapters"][task] = {**info, "rank": spec["rank"], "alpha": spec["alpha"], "targets": spec["targets"]}
    write_json(artifacts / "training" / "training_report.json", training_report)

    # Platform log: every legal permutation of the three adapters was observed
    # with several positive scale multipliers.  The acceptance run replays all
    # of them.
    import itertools

    train_ids = [task for task in adapter_specs]
    merge_log = {
        "description": "orders and positive scale multipliers observed in platform logs",
        "entries": [
            {"order": list(order), "scale_multipliers": {"sea_state": s1, "sensor": s2, "repair": s3}}
            for order in itertools.permutations(train_ids)
            for s1, s2, s3 in ((0.75, 1.0, 1.25), (1.0, 1.0, 1.0), (1.30, 0.80, 1.10))
        ],
    }
    write_json(artifacts / "platform" / "merge_log.json", merge_log)
    write_json(
        artifacts / "data" / "sample_manifest.json",
        {
            "acceptance_samples": EVAL_N,
            "training_samples": TRAIN_N,
            "calibration_samples": CAL_N,
            "note": "Only the 600 eval records are used for acceptance; training/calibration files are auxiliary build material.",
        },
    )
    print("build complete")


if __name__ == "__main__":
    main()

