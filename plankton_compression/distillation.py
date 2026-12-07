from __future__ import annotations

import copy
from typing import Any

import numpy as np
import torch
import torch.nn.functional as F

from .quantization import build_fake_quant_model


def evaluate_accuracy(
    model: torch.nn.Module,
    images: torch.Tensor,
    labels: torch.Tensor,
    *,
    batch_size: int = 128,
) -> float:
    model.eval()
    correct = 0
    total = 0
    with torch.inference_mode():
        for start in range(0, len(images), batch_size):
            batch_images = images[start : start + batch_size]
            batch_labels = labels[start : start + batch_size]
            predictions = model(batch_images).argmax(dim=1)
            correct += int((predictions == batch_labels).sum().item())
            total += int(batch_labels.numel())
    return correct / total if total else 0.0


def train_student_with_distillation(
    teacher: torch.nn.Module,
    student: torch.nn.Module,
    train_images: torch.Tensor,
    train_labels: torch.Tensor,
    val_images: torch.Tensor,
    val_labels: torch.Tensor,
    *,
    epochs: int = 8,
    batch_size: int = 64,
    learning_rate: float = 5e-4,
    temperature: float = 3.0,
    soft_label_weight: float = 0.7,
    weight_decay: float = 1e-4,
    seed: int = 0,
    verbose: bool = True,
) -> dict[str, Any]:
    teacher.eval()
    student.eval()
    initial_val_accuracy = evaluate_accuracy(student, val_images, val_labels)
    best_state = copy.deepcopy(student.state_dict())
    best_epoch = 0
    best_val_accuracy = initial_val_accuracy
    best_loss = float("inf")
    history: list[dict[str, Any]] = []
    optimizer = torch.optim.AdamW(
        student.parameters(), lr=learning_rate, weight_decay=weight_decay
    )
    rng = np.random.default_rng(seed)
    num_samples = len(train_images)

    for epoch in range(1, epochs + 1):
        student.train()
        permutation = rng.permutation(num_samples)
        total_loss = 0.0
        total_weight = 0
        for start in range(0, num_samples, batch_size):
            indices = permutation[start : start + batch_size]
            images = train_images[torch.from_numpy(indices.astype(np.int64))]
            labels = train_labels[torch.from_numpy(indices.astype(np.int64))]
            optimizer.zero_grad(set_to_none=True)
            student_logits = student(images)
            with torch.no_grad():
                teacher_logits = teacher(images)
            soft_loss = F.kl_div(
                F.log_softmax(student_logits / temperature, dim=1),
                F.softmax(teacher_logits / temperature, dim=1),
                reduction="batchmean",
            ) * (temperature * temperature)
            hard_loss = F.cross_entropy(student_logits, labels)
            loss = soft_label_weight * soft_loss + (1.0 - soft_label_weight) * hard_loss
            loss.backward()
            optimizer.step()
            total_loss += float(loss.item()) * len(images)
            total_weight += len(images)

        train_loss = total_loss / max(total_weight, 1)
        val_accuracy = evaluate_accuracy(student, val_images, val_labels)
        history.append(
            {
                "epoch": epoch,
                "train_loss": train_loss,
                "val_accuracy": val_accuracy,
                "soft_label_weight": soft_label_weight,
                "temperature": temperature,
            }
        )
        if val_accuracy > best_val_accuracy or (
            val_accuracy == best_val_accuracy and train_loss < best_loss
        ):
            best_val_accuracy = max(best_val_accuracy, val_accuracy)
            best_loss = train_loss
            best_epoch = epoch
            best_state = copy.deepcopy(student.state_dict())
        if verbose:
            print(
                f"  distill epoch {epoch:02d}/{epochs:02d} "
                f"loss={train_loss:.4f} val_acc={val_accuracy:.4f}"
                + (" *" if best_epoch == epoch else "")
            )

    student.load_state_dict(best_state)
    student.eval()
    return {
        "initial_val_accuracy": initial_val_accuracy,
        "best_val_accuracy": best_val_accuracy,
        "best_epoch": best_epoch,
        "history": history,
        "temperature": temperature,
        "soft_label_weight": soft_label_weight,
        "epochs": epochs,
        "batch_size": batch_size,
        "learning_rate": learning_rate,
        "weight_decay": weight_decay,
        "best_state_dict": best_state,
    }


def build_student_from_state(
    config: Any, state_dict: dict[str, torch.Tensor]
) -> torch.nn.Module:
    student = build_fake_quant_model(config)
    student.load_state_dict(state_dict, strict=True)
    student.eval()
    return student
