"""Low-rank student model with explicit NumPy forward/backward passes.

The student reuses the frozen base embedding table and learns only low-rank
LoRA parameters for the two projection modules.  Back-propagation is written
out explicitly so the toolkit has no deep-learning dependency.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .model import CONTEXT, BaseModel, embed_contexts, softmax
from .vocab import (
    TOKEN_TO_ID,
    VOCAB_SIZE,
)

# Tokens that encode rule-specific boundaries or segment symbols.  They are a
# minority class in the data but are the focus of the editorial acceptance
# criteria, so hard-label CE up-weights them during student training.
SPECIAL_TARGET_IDS = tuple(
    TOKEN_TO_ID[name]
    for name in ("SP", "NB", "NUM", "CTR", "SEG_S", "SEG_E", "FRA")
)


def cross_entropy(probabilities: np.ndarray, labels: np.ndarray) -> float:
    """Mean categorical cross entropy for hard integer labels."""
    probabilities = np.clip(probabilities, 1e-12, 1.0)
    batch = probabilities.shape[0]
    return float(-np.mean(np.log(probabilities[np.arange(batch), labels])))


def soft_cross_entropy(probabilities: np.ndarray, soft_labels: np.ndarray) -> float:
    """Mean cross entropy against a teacher soft-label distribution."""
    probabilities = np.clip(probabilities, 1e-12, 1.0)
    return float(-np.mean(np.sum(soft_labels * np.log(probabilities), axis=-1)))


class AdamState:
    """Minimal Adam optimizer over a dictionary of named parameter arrays."""

    def __init__(self, learning_rate: float, beta1: float = 0.9, beta2: float = 0.999,
                 epsilon: float = 1e-8):
        self.learning_rate = float(learning_rate)
        self.beta1 = float(beta1)
        self.beta2 = float(beta2)
        self.epsilon = float(epsilon)
        self.t = 0
        self.m: dict[str, np.ndarray] = {}
        self.v: dict[str, np.ndarray] = {}

    def step(self, params: dict[str, np.ndarray], grads: dict[str, np.ndarray]) -> None:
        self.t += 1
        for name, grad in grads.items():
            if name not in self.m:
                self.m[name] = np.zeros_like(params[name])
                self.v[name] = np.zeros_like(params[name])
            self.m[name] = self.beta1 * self.m[name] + (1.0 - self.beta1) * grad
            self.v[name] = self.beta2 * self.v[name] + (1.0 - self.beta2) * grad**2
            m_hat = self.m[name] / (1.0 - self.beta1**self.t)
            v_hat = self.v[name] / (1.0 - self.beta2**self.t)
            params[name] -= self.learning_rate * m_hat / (np.sqrt(v_hat) + self.epsilon)


@dataclass
class StudentConfig:
    """Student architecture loaded from the JSON configuration."""

    hidden_dim: int
    layers: int
    lora_rank: int


class LowRankStudent:
    """A small student whose only trainable state is four LoRA matrices."""

    # A1/B1 adapt the input->hidden projection, A2/B2 the hidden->output
    # projection and A0/B0 provide a low-rank direct input->logits path that
    # bypasses the tanh bottleneck for near-linear rule markers.
    PARAM_NAMES = ("A1", "B1", "A2", "B2", "A0", "B0")

    def __init__(self, base: BaseModel, config: StudentConfig, seed: int):
        self.base = base
        self.config = config
        self.seed = int(seed)
        self.rank = int(config.lora_rank)
        self.hidden_dim = int(base.hidden_dim)
        if config.layers != 1:
            # The deterministic base topology has one hidden layer; the config
            # field is retained and validated for the stated schema.
            raise ValueError("this implementation supports layers=1")
        if int(config.hidden_dim) != self.hidden_dim:
            raise ValueError(
                "student hidden_dim must match the frozen base hidden_dim; "
                "low-rank capacity is controlled by lora_rank"
            )
        rng = np.random.default_rng(self.seed)
        input_dim = base.input_dim
        # A matrices get small Gaussian initialization; B matrices are zero, so
        # the initial LoRA delta and student logits start exactly at zero.
        self.params = {
            "A1": (rng.standard_normal((self.rank, self.hidden_dim)) * 0.02),
            "B1": np.zeros((input_dim, self.rank), dtype=np.float64),
            "A2": (rng.standard_normal((self.rank, VOCAB_SIZE)) * 0.02),
            "B2": np.zeros((self.hidden_dim, self.rank), dtype=np.float64),
            # Direct path uses the standard LoRA layout B(in? no): A0 maps the
            # input down to rank, B0 maps rank up to vocab, delta = B0 @ A0.
            "A0": (rng.standard_normal((self.rank, input_dim)) * 0.02),
            "B0": np.zeros((VOCAB_SIZE, self.rank), dtype=np.float64),
        }

    def effective_weights(self, params: dict[str, np.ndarray] | None = None):
        """Return effective student W1/W2 from frozen base plus LoRA deltas."""
        params = self.params if params is None else params
        delta1 = params["B1"] @ params["A1"]
        delta2 = params["B2"] @ params["A2"]
        return self.base.W1 + delta1, self.base.W2 + delta2

    def direct_delta(self, params: dict[str, np.ndarray]) -> np.ndarray:
        """Return the direct input->logits LoRA delta of shape (in, vocab)."""
        # B0 (vocab, rank) @ A0 (rank, input) -> (vocab, input), transpose to
        # the forward (input, vocab) layout.
        return (params["B0"] @ params["A0"]).T

    def forward(
        self,
        contexts: np.ndarray,
        params: dict[str, np.ndarray] | None = None,
        domain_ids: np.ndarray | None = None,
    ):
        """Run the student and cache tensors needed for back-propagation."""
        params = self.params if params is None else params
        x = embed_contexts(contexts, self.base, domain_ids=domain_ids)
        W1, W2 = self.effective_weights(params)
        pre = x @ W1
        hidden = np.tanh(pre)
        logits = hidden @ W2 + x @ self.direct_delta(params)
        cache = {"x": x, "pre": pre, "hidden": hidden, "W1": W1, "W2": W2}
        return logits, cache

    def predict_proba(
        self,
        contexts: np.ndarray,
        params: dict[str, np.ndarray] | None = None,
        temperature: float = 1.0,
        domain_ids: np.ndarray | None = None,
    ) -> np.ndarray:
        """Return student softmax probabilities for evaluation."""
        logits, _ = self.forward(contexts, params, domain_ids=domain_ids)
        return softmax(logits, temperature=temperature)

    def backward(
        self,
        cache: dict[str, np.ndarray],
        grad_logits: np.ndarray,
        params: dict[str, np.ndarray],
    ) -> dict[str, np.ndarray]:
        """Back-propagate a logits gradient to the four LoRA matrices."""
        x = cache["x"]
        hidden = cache["hidden"]
        pre = cache["pre"]
        # Output projection: logits = hidden @ W2, W2 = W2_base + B2 @ A2.
        grad_hidden = grad_logits @ params["A2"].T @ params["B2"].T
        grad_delta2 = hidden.T @ grad_logits
        grad_B2 = grad_delta2 @ params["A2"].T
        grad_A2 = params["B2"].T @ grad_delta2

        # Hidden tanh and input projection: pre = x @ W1, W1 = W1_base + B1A1.
        grad_pre = grad_hidden * (1.0 - np.tanh(pre) ** 2)
        grad_delta1 = x.T @ grad_pre
        grad_B1 = grad_delta1 @ params["A1"].T
        grad_A1 = params["B1"].T @ grad_delta1

        # Direct path: direct_logits = x @ (B0 @ A0)^T = x @ A0^T @ B0^T.
        grad_direct_delta = x.T @ grad_logits  # (input, vocab)
        # delta_forward = A0^T B0^T; gradients wrt the B0 @ A0 factor pair.
        grad_A0 = params["B0"].T @ grad_direct_delta.T  # (rank, input)
        grad_B0 = grad_direct_delta.T @ params["A0"].T  # (vocab, rank)
        return {
            "A1": grad_A1,
            "B1": grad_B1,
            "A2": grad_A2,
            "B2": grad_B2,
            "A0": grad_A0,
            "B0": grad_B0,
        }

    def train(
        self,
        contexts: np.ndarray,
        hard_labels: np.ndarray,
        soft_labels: np.ndarray,
        domain_idx: np.ndarray,
        config: dict,
    ) -> dict:
        """Train the LoRA student and return per-epoch soft/hard loss logs.

        The total objective is::

            L = soft_weight * CE_T(p_student/T, soft) + hard_weight * CE(p, y)

        Shuffling uses the student's fixed seed and therefore reproduces the
        exact same batch and loss sequence on repeated runs.
        """
        train_cfg = config["training"]
        epochs = int(train_cfg["epochs"])
        batch_size = int(train_cfg["batch_size"])
        learning_rate = float(train_cfg["learning_rate"])
        soft_weight = float(train_cfg["soft_loss_weight"])
        hard_weight = float(train_cfg["hard_loss_weight"])
        special_weight = float(train_cfg.get("special_class_weight", 2.0))
        distill_temperature = float(config["distillation"]["temperature"])
        special_ids = np.asarray(SPECIAL_TARGET_IDS, dtype=np.int64)

        optimizer = AdamState(learning_rate=learning_rate)
        rng = np.random.default_rng(self.seed + 701)
        sample_count = contexts.shape[0]
        logs = []
        for epoch in range(1, epochs + 1):
            order = rng.permutation(sample_count)
            epoch_soft = []
            epoch_hard = []
            for start in range(0, sample_count, batch_size):
                batch_idx = order[start:start + batch_size]
                batch_contexts = contexts[batch_idx]
                batch_hard = hard_labels[batch_idx]
                batch_soft = soft_labels[batch_idx]
                batch_domains = domain_idx[batch_idx]

                logits, cache = self.forward(
                    batch_contexts, domain_ids=batch_domains
                )
                batch = logits.shape[0]
                probs_t = softmax(logits, temperature=distill_temperature)
                probs = softmax(logits, temperature=1.0)

                soft_loss = soft_cross_entropy(probs_t, batch_soft)
                hard_loss = cross_entropy(probs, batch_hard)
                sample_weights = np.where(
                    np.isin(batch_hard, special_ids), special_weight, 1.0
                )
                weighted_hard_loss = float(
                    -np.sum(
                        sample_weights
                        * np.log(np.clip(probs[np.arange(batch), batch_hard], 1e-12, 1.0))
                    )
                    / np.sum(sample_weights)
                )
                epoch_soft.append(soft_loss)
                epoch_hard.append(weighted_hard_loss)

                # Gradient of mean soft CE through temperature-scaled softmax.
                grad_soft = (
                    soft_weight
                    * (probs_t - batch_soft)
                    / (batch * distill_temperature)
                )
                grad_hard = hard_weight * (probs - np.eye(VOCAB_SIZE)[batch_hard]) / batch
                grad_hard *= sample_weights[:, None]
                grad_hard *= batch / np.sum(sample_weights)
                grad_logits = grad_soft + grad_hard
                grads = self.backward(cache, grad_logits, self.params)
                optimizer.step(self.params, grads)

            logs.append(
                {
                    "epoch": epoch,
                    "soft_loss": float(np.mean(epoch_soft)),
                    "hard_loss": float(np.mean(epoch_hard)),
                    "total_loss": float(
                        soft_weight * np.mean(epoch_soft)
                        + hard_weight * np.mean(epoch_hard)
                    ),
                }
            )
        return {
            "logs": logs,
            "epochs": epochs,
            "batch_size": batch_size,
            "learning_rate": learning_rate,
            "soft_loss_weight": soft_weight,
            "hard_loss_weight": hard_weight,
            "distillation_temperature": distill_temperature,
            "context": CONTEXT,
        }

    def state_dict(self) -> dict[str, list]:
        """Serialize trainable parameters as JSON-ready nested lists."""
        return {name: array.tolist() for name, array in self.params.items()}

    def load_state_dict(self, state: dict[str, list]) -> None:
        """Load trainable parameters from a serialized state dictionary."""
        for name in self.PARAM_NAMES:
            if name not in state:
                raise ValueError(f"student state missing parameter {name}")
            self.params[name] = np.asarray(state[name], dtype=np.float64)

    def num_trainable_parameters(self) -> int:
        """Count scalar low-rank student parameters."""
        return int(sum(array.size for array in self.params.values()))


def build_student(base: BaseModel, config: dict) -> LowRankStudent:
    """Construct the student from the student section of the JSON config."""
    student_cfg = StudentConfig(
        hidden_dim=int(config["student"]["hidden_dim"]),
        layers=int(config["student"]["layers"]),
        lora_rank=int(config["student"]["lora_rank"]),
    )
    return LowRankStudent(base, student_cfg, seed=int(config["seed"]))


__all__ = [
    "StudentConfig",
    "LowRankStudent",
    "build_student",
    "cross_entropy",
    "soft_cross_entropy",
]
