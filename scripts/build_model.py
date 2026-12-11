"""Build the fixed parameter file for the tide CNN.

This script is not part of the serving path.  It trains a compact network on
deterministic synthetic tidal shapes and writes plain NPZ arrays that the
NumPy inference implementation loads.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F

ROOT = Path(__file__).resolve().parents[1]
WEIGHTS_PATH = ROOT / "artifacts" / "model_weights.npz"


class TrainingModel(torch.nn.Module):
    def __init__(self) -> None:
        super().__init__()
        self.conv0 = torch.nn.Conv1d(1, 8, 7, padding=3)
        self.conv1 = torch.nn.Conv1d(8, 8, 5, padding=2)
        self.head = torch.nn.Conv1d(8, 4, 1)

    def forward(self, values: torch.Tensor, valid: torch.Tensor) -> torch.Tensor:
        valid_f = valid.to(dtype=values.dtype)
        count = valid_f.sum(dim=1, keepdim=True).clamp_min(1.0)
        mean = (values * valid_f).sum(dim=1, keepdim=True) / count
        centered = (values - mean) * valid_f
        variance = (centered * centered).sum(dim=1, keepdim=True) / count
        normalized = centered / torch.sqrt(variance + 1e-6)
        values_bins = F.adaptive_avg_pool1d(normalized.unsqueeze(1), 128)
        count_bins = F.adaptive_avg_pool1d(valid_f.unsqueeze(1), 128)
        bins = values_bins / count_bins.clamp_min(1e-12)
        hidden = F.relu(self.conv0(bins))
        hidden = F.relu(self.conv1(hidden))
        logits = self.head(hidden).transpose(1, 2)
        logits = logits.masked_fill(count_bins.transpose(1, 2) <= 0, -1e30)
        per_bin = torch.softmax(logits, dim=-1)
        total = count_bins.sum(dim=2).clamp_min(1e-12)
        record = (per_bin * count_bins.transpose(1, 2)).sum(dim=1) / total
        return torch.log(record.clamp_min(1e-9))


def synthetic_batch(rng: np.random.Generator, size: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    length = 512
    labels = rng.integers(0, 4, size=size)
    values = np.zeros((size, length), dtype=np.float32)
    valid = np.zeros((size, length), dtype=np.float32)
    for row, label in enumerate(labels):
        actual_length = int(rng.integers(96, length + 1))
        t = np.arange(actual_length, dtype=np.float64) / float(length)
        phase = rng.uniform(0.0, 2.0 * np.pi)
        noise = rng.normal(0.0, 0.10, size=actual_length)
        if label == 0:
            signal = 1.0 * np.sin(2 * np.pi * 2.0 * t + phase)
            signal += 0.22 * np.sin(2 * np.pi * 4.0 * t + 0.4 * phase)
        elif label == 1:
            signal = 1.0 * np.sin(2 * np.pi * 1.0 * t + phase)
            signal += 0.16 * np.sin(2 * np.pi * 2.0 * t)
        elif label == 2:
            signal = 0.78 * np.sin(2 * np.pi * 1.0 * t + phase)
            signal += 0.78 * np.sin(2 * np.pi * 2.0 * t + 0.7 * phase)
        else:
            signal = 0.72 * np.sin(2 * np.pi * 1.0 * t + phase)
            signal += 0.36 * np.sin(2 * np.pi * 0.5 * t + 0.3 * phase)
            noise = rng.normal(0.0, 0.30, size=actual_length)
        signal = signal + noise
        scale = rng.uniform(35.0, 180.0)
        offset = rng.uniform(-80.0, 80.0)
        values[row, :actual_length] = np.rint(signal * scale + offset)
        valid[row, :actual_length] = 1.0

        tail = int(rng.integers(0, max(1, actual_length // 2 + 1)))
        if tail:
            valid[row, actual_length - tail : actual_length] = 0.0
        if actual_length > 24 and rng.random() < 0.20:
            gap_length = int(rng.integers(1, max(2, actual_length // 12)))
            gap_start = int(rng.integers(4, actual_length - gap_length - 4))
            valid[row, gap_start : gap_start + gap_length] = 0.0
        if rng.random() < 0.04:
            valid[row, :] = 0.0
    return values, valid, labels


def main() -> None:
    torch.manual_seed(20261211)
    rng = np.random.default_rng(20261211)
    model = TrainingModel()
    model.train()
    optimizer = torch.optim.Adam(model.parameters(), lr=2e-3)
    for step in range(320):
        values, valid, labels = synthetic_batch(rng, 128)
        optimizer.zero_grad(set_to_none=True)
        log_probabilities = model(
            torch.from_numpy(values), torch.from_numpy(valid)
        )
        loss = F.nll_loss(
            log_probabilities.reshape(-1, 4), torch.from_numpy(labels)
        )
        loss.backward()
        optimizer.step()
        if step % 40 == 0:
            print(f"step={step:03d} loss={loss.item():.6f}")

    arrays: dict[str, np.ndarray] = {}
    for name, parameter in model.state_dict().items():
        arrays[name] = parameter.detach().cpu().numpy().astype(np.float64)
    WEIGHTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(WEIGHTS_PATH, **arrays)
    print(f"wrote {WEIGHTS_PATH} ({WEIGHTS_PATH.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
