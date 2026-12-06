from __future__ import annotations

import copy
import math
import threading
import time
from pathlib import Path

import torch

from .batches import (
    CorpusStore,
    build_validation_sets,
    collate_entries,
    load_training_schedule,
    split_entries,
)
from .config import ensure_dir, read_json, write_json
from .deterministic import restore_rng_state, rng_state_snapshot, tensor_state_hash, value_hash
from .model import (
    TransformerConfig,
    build_model,
    load_full_state_into_model,
    masked_lm_loss,
)
from .tokenizer import DomainTokenizer


def _plan_chunks(entries: list[dict], gradient_accumulation: int, data_parallel: int) -> list[list[list[dict]]]:
    if len(entries) % gradient_accumulation != 0:
        raise ValueError("effective batch cannot be evenly split across accumulation steps")
    chunks: list[list[list[dict]]] = []
    for chunk in split_entries(entries, gradient_accumulation):
        if len(chunk) % data_parallel != 0:
            raise ValueError("accumulation chunk cannot be evenly split across data-parallel replicas")
        chunks.append(split_entries(chunk, data_parallel))
    return chunks


@torch.no_grad()
def evaluate_model(
    model: torch.nn.Module,
    general_batches: list[dict],
    term_batches: list[dict],
    tokenizer: DomainTokenizer,
    domain_terms: set[str] | None = None,
) -> dict:
    previous_mode = model.training
    model.eval()
    total_loss = 0.0
    total_active = 0
    for batch in general_batches:
        logits = model(batch["input_ids"])
        active = int(batch["labels"].ne(-100).sum())
        total_loss += float(
            masked_lm_loss(logits, batch["labels"], reduction="sum").detach()
        )
        total_active += active
    validation_loss = total_loss / max(total_active, 1)

    term_correct = 0
    term_correct_top5 = 0
    term_correct_top20 = 0
    term_total = 0
    term_frequency: dict[str, int] = {}
    term_correct_frequency: dict[str, int] = {}
    term_types_with_domain_candidate: set[str] = set()
    all_term_types: set[str] = set()
    domain_term_set = domain_terms or set()
    for batch in term_batches:
        logits = model(batch["input_ids"])
        predictions = logits.argmax(dim=-1)
        top5 = logits.topk(min(5, logits.shape[-1]), dim=-1).indices
        top20 = logits.topk(min(20, logits.shape[-1]), dim=-1).indices
        active_positions = batch["labels"].ne(-100)
        for row, col in active_positions.nonzero(as_tuple=False).tolist():
            label = int(batch["labels"][row, col])
            term = tokenizer.vocab[label]
            all_term_types.add(term)
            term_total += 1
            term_frequency[term] = term_frequency.get(term, 0) + 1
            if int(predictions[row, col]) == label:
                term_correct += 1
                term_correct_frequency[term] = term_correct_frequency.get(term, 0) + 1
            if any(int(candidate) == label for candidate in top5[row, col]):
                term_correct_top5 += 1
            if any(int(candidate) == label for candidate in top20[row, col]):
                term_correct_top20 += 1
            predicted_domain_terms = {
                tokenizer.vocab[int(candidate)]
                for candidate in top20[row, col]
                if tokenizer.vocab[int(candidate)] in domain_term_set
            }
            if predicted_domain_terms:
                term_types_with_domain_candidate.add(term)

    covered_vocabulary_terms = (
        len(set(domain_term_set) & set(tokenizer.vocab)) if domain_term_set else len(all_term_types)
    )
    vocabulary_coverage = (
        covered_vocabulary_terms / len(domain_term_set) if domain_term_set else 1.0
    )
    candidate_coverage = (
        len(term_types_with_domain_candidate) / max(len(all_term_types), 1)
    )
    model.train(previous_mode)
    return {
        "masked_lm_loss": validation_loss,
        "masked_token_count": total_active,
        "vegetation_term_coverage": candidate_coverage,
        "vegetation_term_vocabulary_coverage": vocabulary_coverage,
        "vegetation_term_coverage_definition": (
            "fraction of validation vegetation-term types for which at least one "
            "domain term appears in the model's Top-20 candidates"
        ),
        "masked_vegetation_term_top1_accuracy": term_correct / max(term_total, 1),
        "masked_vegetation_term_top5_accuracy": term_correct_top5 / max(term_total, 1),
        "masked_vegetation_term_top20_accuracy": term_correct_top20 / max(term_total, 1),
        "vegetation_term_candidate_coverage_top20": candidate_coverage,
        "masked_vegetation_tokens": term_total,
        "correct_masked_vegetation_tokens": term_correct,
        "vegetation_term_coverage_by_term": {
            term: {
                "masked": term_frequency[term],
                "correct": term_correct_frequency.get(term, 0),
                "coverage": term_correct_frequency.get(term, 0) / term_frequency[term],
            }
            for term in sorted(term_frequency)
        },
    }


class LocalTrainer:
    """In-process data-parallel replicas plus gradient accumulation."""

    def __init__(
        self,
        data_dir: str | Path,
        artifact_dir: str | Path,
        initial_checkpoint: dict,
        plan_name: str,
        plan: dict,
        seed: int,
        run_id: str,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.artifact_dir = Path(artifact_dir)
        self.initial_checkpoint = initial_checkpoint
        self.plan_name = plan_name
        self.plan = plan
        self.seed = seed
        self.run_id = run_id
        self.model_config = TransformerConfig.from_dict(
            initial_checkpoint["model_config"]["architecture"]
        )
        self.training_config = initial_checkpoint["model_config"]["training"]
        self.tokenizer = DomainTokenizer.load(
            self.data_dir / "configs" / "tokenizer_vocab.json",
            max_seq_len=self.model_config.max_seq_len,
        )
        schema = read_json(self.data_dir / "configs" / "schema.json")
        self.domain_terms = set(schema["vegetation_terms"])
        self.corpus = CorpusStore.load(self.data_dir)
        self.schedule = load_training_schedule(self.data_dir)
        self.general_validation, self.term_validation, _ = build_validation_sets(
            self.data_dir,
            self.tokenizer,
            self.training_config["mask_probability"],
            seed,
        )
        self.run_dir = ensure_dir(self.artifact_dir / "runs" / run_id)
        self.snapshot_dir = ensure_dir(self.run_dir / "snapshots")
        self.record_path = self.run_dir / "record.json"
        self.checkpoint_path = self.run_dir / "checkpoint.pt"
        self.record_lock = threading.Lock()

        data_parallel = int(plan["data_parallel"])
        gradient_accumulation = int(plan["gradient_accumulation"])
        if self.schedule["effective_batch_size"] % (data_parallel * gradient_accumulation) != 0:
            raise ValueError("effective batch must be divisible by data_parallel * gradient_accumulation")
        self.data_parallel = data_parallel
        self.gradient_accumulation = gradient_accumulation

        initial_state = {
            key: value.detach().clone()
            for key, value in initial_checkpoint["state_dict"].items()
        }
        self.replicas = []
        for _ in range(data_parallel):
            model = build_model(self.model_config)
            load_full_state_into_model(model, initial_state)
            self.replicas.append(model)
        self.optimizer = torch.optim.AdamW(
            self.replicas[0].parameters(),
            lr=float(self.training_config["learning_rate"]),
            weight_decay=float(self.training_config["weight_decay"]),
        )
        self.record = self._new_record()
        self.next_update = 0

    def _new_record(self) -> dict:
        return {
            "format_version": 1,
            "run_id": self.run_id,
            "seed": self.seed,
            "mode": "local_data_parallel_gradient_accumulation",
            "plan_name": self.plan_name,
            "config_summary": {
                "plan": copy.deepcopy(self.plan),
                "model": self.model_config.to_dict(),
                "training": copy.deepcopy(self.training_config),
                "effective_batch_size": self.schedule["effective_batch_size"],
                "data_parallel": self.data_parallel,
                "gradient_accumulation": self.gradient_accumulation,
                "tensor_parallel": 1,
            },
            "init_snapshot_hash": self.initial_checkpoint["state_hash"],
            "sample_order_hash": self.schedule["sample_order_hash"],
            "tokenizer_vocab_hash": value_hash(self.tokenizer.vocab),
            "loss_curve": [],
            "gradient_norms": [],
            "gradient_sync_log": [],
            "shard_snapshot_refs": [],
            "weight_snapshot_refs": [],
            "curriculum": self.schedule["curriculum"],
            "validation_metrics": None,
            "throughput": None,
            "status": "initialized",
        }

    def _save(self) -> None:
        state = self.replicas[0].state_dict()
        torch.save(
            {
                "format_version": 1,
                "run_id": self.run_id,
                "next_update": self.next_update,
                "model_state": state,
                "optimizer_state": self.optimizer.state_dict(),
                "state_hash": tensor_state_hash(state),
                "init_snapshot_hash": self.initial_checkpoint["state_hash"],
                "sample_order_hash": self.schedule["sample_order_hash"],
                "record": self.record,
                "rng_state": rng_state_snapshot(),
            },
            self.checkpoint_path,
        )
        with self.record_lock:
            write_json(self.record_path, self.record)

    def _collate_subset(self, entries: list[dict]) -> dict:
        return collate_entries(
            entries,
            self.corpus,
            self.tokenizer,
            self.training_config["mask_probability"],
        )

    def _run_update(self, update: dict) -> tuple[float, float]:
        chunks = _plan_chunks(
            update["samples"],
            self.gradient_accumulation,
            self.data_parallel,
        )
        subsets: list[list[dict]] = [subset for chunk in chunks for subset in chunk]
        collated = [self._collate_subset(subset) for subset in subsets]
        total_active = sum(batch["active_mask_count"] for batch in collated)
        if total_active <= 0:
            raise RuntimeError("training batch has no active masked tokens")

        accumulated: dict[str, torch.Tensor] = {
            name: torch.zeros_like(parameter)
            for name, parameter in self.replicas[0].named_parameters()
        }
        total_loss_sum = 0.0
        subset_cursor = 0
        for chunk in chunks:
            for replica_index in range(self.data_parallel):
                replica = self.replicas[replica_index]
                batch = collated[subset_cursor]
                subset_cursor += 1
                replica.zero_grad(set_to_none=True)
                logits = replica(batch["input_ids"])
                sum_loss = masked_lm_loss(logits, batch["labels"], reduction="sum")
                total_loss_sum += float(sum_loss.detach())
                scaled_loss = sum_loss / total_active
                scaled_loss.backward()
                for name, parameter in replica.named_parameters():
                    if parameter.grad is not None:
                        accumulated[name] += parameter.grad.detach()
            # All data-parallel replicas process the same accumulation slot.

        for name, parameter in self.replicas[0].named_parameters():
            parameter.grad = accumulated[name]
        norm_squared = sum(float(parameter.grad.square().sum()) for parameter in self.replicas[0].parameters())
        gradient_norm_value = math.sqrt(norm_squared)
        self.optimizer.step()
        self.optimizer.zero_grad(set_to_none=True)

        updated_state = self.replicas[0].state_dict()
        for replica_index in range(1, self.data_parallel):
            self.replicas[replica_index].load_state_dict(
                {key: value.detach().clone() for key, value in updated_state.items()}
            )
        average_loss = total_loss_sum / total_active
        return average_loss, gradient_norm_value

    def train(self, max_updates: int | None = None) -> dict:
        start_wall = time.perf_counter()
        start_update = self.next_update
        previous_throughput = self.record.get("throughput") if start_update > 0 else None
        if self.next_update == 0:
            self.record["status"] = "training"
        end_update = len(self.schedule["updates"])
        if max_updates is not None:
            end_update = min(end_update, start_update + max_updates)

        for update_index in range(start_update, end_update):
            update = self.schedule["updates"][update_index]
            loss, grad_norm = self._run_update(update)
            self.next_update = update_index + 1
            entry = {
                "step": update_index,
                "stage_index": update["stage_index"],
                "stage": update["stage"],
                "loss": loss,
                "gradient_norm": grad_norm,
                "samples": [sample["sample_id"] for sample in update["samples"]],
            }
            self.record["loss_curve"].append(entry)
            self.record["gradient_norms"].append(
                {
                    "step": update_index,
                    "gradient_norm": grad_norm,
                    "scope": "all_parameters",
                }
            )
            self.record["gradient_sync_log"].append(
                {
                    "step": update_index,
                    "data_parallel_replicas": self.data_parallel,
                    "accumulation_steps": self.gradient_accumulation,
                    "operation": "sum_scaled_replica_gradients",
                    "optimizer_updates": 1,
                }
            )
            next_stage = (
                self.schedule["updates"][update_index + 1]["stage_index"]
                if update_index + 1 < len(self.schedule["updates"])
                else None
            )
            if (
                next_stage is None
                or next_stage != update["stage_index"]
                or update_index + 1 == end_update
            ):
                snapshot_name = f"stage_{update['stage_index']}_end_step_{update_index:04d}.pt"
                torch.save(self.replicas[0].state_dict(), self.snapshot_dir / snapshot_name)
                self.record["weight_snapshot_refs"].append(
                    {
                        "step": update_index,
                        "path": str((self.snapshot_dir / snapshot_name).relative_to(self.run_dir)),
                        "state_hash": tensor_state_hash(self.replicas[0].state_dict()),
                    }
                )
            self._save()
        self._save()

        elapsed = time.perf_counter() - start_wall
        samples_seen = sum(
            len(self.schedule["updates"][index]["samples"])
            for index in range(start_update, self.next_update)
        )
        previous_elapsed = float((previous_throughput or {}).get("elapsed_seconds", 0.0))
        previous_updates = int((previous_throughput or {}).get("updates_run", 0))
        previous_samples = int((previous_throughput or {}).get("samples_seen", 0))
        total_elapsed = previous_elapsed + elapsed
        total_updates = previous_updates + self.next_update - start_update
        total_samples = previous_samples + samples_seen
        self.record["throughput"] = {
            "elapsed_seconds": total_elapsed,
            "updates_run": total_updates,
            "samples_seen": total_samples,
            "samples_per_second": total_samples / total_elapsed if total_elapsed > 0 else 0.0,
            "updates_per_second": total_updates / total_elapsed if total_elapsed > 0 else 0.0,
        }
        self.record["validation_metrics"] = evaluate_model(
            self.replicas[0],
            self.general_validation,
            self.term_validation,
            self.tokenizer,
            self.domain_terms,
        )
        self.record["status"] = (
            "complete" if self.next_update == len(self.schedule["updates"]) else "partial"
        )
        final_state = self.replicas[0].state_dict()
        self.record["final_state_hash"] = tensor_state_hash(final_state)
        self._save()
        return self.record

    def load_partial(self) -> None:
        if not self.checkpoint_path.exists():
            raise FileNotFoundError(f"checkpoint not found: {self.checkpoint_path}")
        checkpoint = torch.load(self.checkpoint_path, map_location="cpu", weights_only=False)
        if checkpoint["init_snapshot_hash"] != self.initial_checkpoint["state_hash"]:
            raise ValueError("checkpoint initial snapshot differs from the shared snapshot")
        if checkpoint["sample_order_hash"] != self.schedule["sample_order_hash"]:
            raise ValueError("checkpoint sample order differs from the shared schedule")
        self.replicas[0].load_state_dict(checkpoint["model_state"])
        self.optimizer.load_state_dict(checkpoint["optimizer_state"])
        for replica_index in range(1, self.data_parallel):
            self.replicas[replica_index].load_state_dict(
                {key: value.detach().clone() for key, value in checkpoint["model_state"].items()}
            )
        self.next_update = int(checkpoint["next_update"])
        self.record = checkpoint["record"]
        restore_rng_state(checkpoint["rng_state"])


def run_local_training(
    data_dir: str | Path,
    artifact_dir: str | Path,
    initial_checkpoint: dict,
    plans_file: dict,
    plan_name: str,
    seed: int,
    run_id: str | None = None,
    max_updates: int | None = None,
    resume: bool = False,
) -> dict:
    if plan_name not in plans_file["plans"]:
        raise KeyError(f"unknown parallel plan: {plan_name}")
    plan = plans_file["plans"][plan_name]
    run_id = run_id or f"{plan_name}-seed{seed}"
    trainer = LocalTrainer(
        data_dir,
        artifact_dir,
        initial_checkpoint,
        plan_name,
        plan,
        seed,
        run_id,
    )
    if resume:
        trainer.load_partial()
    return trainer.train(max_updates=max_updates)


def load_run_record(artifact_dir: str | Path, run_id: str) -> dict:
    path = Path(artifact_dir) / "runs" / run_id / "record.json"
    if not path.exists():
        raise FileNotFoundError(f"run record not found: {run_id}")
    return read_json(path)


def probe_local_parallel_gradients(
    data_dir: str | Path,
    initial_checkpoint: dict,
    plan: dict,
    seed: int,
    probe_updates: int = 3,
) -> list[dict]:
    """Measure data-parallel/accumulation gradients without changing parameters."""
    data_dir = Path(data_dir)
    model_config = TransformerConfig.from_dict(initial_checkpoint["model_config"]["architecture"])
    training_config = initial_checkpoint["model_config"]["training"]
    tokenizer = DomainTokenizer.load(
        data_dir / "configs" / "tokenizer_vocab.json",
        max_seq_len=model_config.max_seq_len,
    )
    corpus = CorpusStore.load(data_dir)
    schedule = load_training_schedule(data_dir)
    data_parallel = int(plan["data_parallel"])
    gradient_accumulation = int(plan["gradient_accumulation"])
    if schedule["effective_batch_size"] % (data_parallel * gradient_accumulation) != 0:
        raise ValueError("invalid data-parallel/accumulation plan for the shared schedule")

    initial_state = {
        key: value.detach().clone()
        for key, value in initial_checkpoint["state_dict"].items()
    }
    replicas = [build_model(model_config) for _ in range(data_parallel)]
    for replica in replicas:
        load_full_state_into_model(replica, initial_state)

    results = []
    for update in schedule["updates"][:probe_updates]:
        chunks = _plan_chunks(
            update["samples"],
            gradient_accumulation,
            data_parallel,
        )
        subsets = [subset for chunk in chunks for subset in chunk]
        collated = [
            collate_entries(
                subset,
                corpus,
                tokenizer,
                float(training_config["mask_probability"]),
            )
            for subset in subsets
        ]
        total_active = sum(batch["active_mask_count"] for batch in collated)
        accumulated = {
            name: torch.zeros_like(parameter)
            for name, parameter in replicas[0].named_parameters()
        }
        total_loss_sum = 0.0
        cursor = 0
        for chunk in chunks:
            for replica_index in range(data_parallel):
                replica = replicas[replica_index]
                batch = collated[cursor]
                cursor += 1
                replica.zero_grad(set_to_none=True)
                logits = replica(batch["input_ids"])
                sum_loss = masked_lm_loss(logits, batch["labels"], reduction="sum")
                total_loss_sum += float(sum_loss.detach())
                (sum_loss / total_active).backward()
                for name, parameter in replica.named_parameters():
                    if parameter.grad is not None:
                        accumulated[name] += parameter.grad.detach()
        norm_squared = sum(float(value.square().sum()) for value in accumulated.values())
        results.append(
            {
                "step": int(update["global_step"]),
                "loss": total_loss_sum / total_active,
                "gradient_norm": math.sqrt(norm_squared),
                "active_mask_tokens": total_active,
                "data_parallel": data_parallel,
                "gradient_accumulation": gradient_accumulation,
                "subsets": len(subsets),
            }
        )
    return results
