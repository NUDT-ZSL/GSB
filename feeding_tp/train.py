"""张量并行训练：每步对每层梯度分片做 All-Reduce，支持故障注入与检查点续训。"""

import json
import os
import time

import torch
import torch.distributed as dist
import torch.multiprocessing as mp
import torch.nn.functional as F

from .checkpoint import latest_checkpoint, load_checkpoint, save_checkpoint
from .comm import CommLogger, destroy_process_group, find_free_port, init_process_group, timed_all_reduce
from .config import MODEL_CONFIG, SEED, TRAIN_CONFIG
from .dataset import encode, load_dataset
from .model import BehaviorModel, replicated_tensor_names
from .sharding import reassemble, state_dict_hash

FAULT_EXIT_CODE = 3


class FaultInjected(RuntimeError):
    pass


def _group_mapping(mapping):
    """按切分规则顺序把映射表分组为 {tensor: [entries...]}（保持 rank 顺序）。"""
    grouped = {}
    for entry in mapping:
        grouped.setdefault(entry["tensor"], []).append(entry)
    return grouped


def _sync_gradients(model, grouped_mapping, replicated_names, world_size, logger, round_idx, step):
    params = dict(model.named_parameters())
    for tensor_name, entries in grouped_mapping.items():
        grad = params[tensor_name].grad
        for entry in entries:
            axis, (start, end) = entry["axis"], entry["offset"]
            view = grad[start:end] if axis == 0 else grad[:, start:end]
            reduced = timed_all_reduce(view, logger, round_idx, step, tensor_name,
                                       entry["rank"], axis, entry["offset"])
            view.copy_(reduced / world_size)
    for name in replicated_names:
        grad = params[name].grad
        reduced = timed_all_reduce(grad, logger, round_idx, step, name, -1, -1, None)
        grad.copy_(reduced / world_size)


def _evaluate(model, test_samples):
    model.eval()
    correct_g = correct_i = 0
    with torch.no_grad():
        for s in test_samples:
            ids = torch.tensor([encode(s["text"])], dtype=torch.long)
            g_logits, i_logits = model(ids)
            correct_g += int(g_logits.argmax(dim=1).item() == s["group_label"])
            correct_i += int(i_logits.argmax(dim=1).item() == s["individual_label"])
    model.train()
    n = len(test_samples)
    return correct_g / n, correct_i / n


def _write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)


def _worker(rank, world_size, port, args):
    torch.manual_seed(SEED)
    init_process_group(rank, world_size, port)
    try:
        _run(rank, world_size, args)
    finally:
        destroy_process_group()


def _run(rank, world_size, args):
    run_dir = args["run_dir"]
    data = load_dataset(args["data_dir"])
    plan = data["plan"]
    batches = plan["batches"]
    epochs = args["epochs"]
    lr = args["lr"]
    fault_at_step = args.get("fault_at_step")

    snapshot = torch.load(args["snapshot_path"], weights_only=False)
    init_state = snapshot["state_dict"]
    snapshot_hash = snapshot["snapshot_hash"]

    with open(args["mapping_path"], encoding="utf-8") as f:
        mapping_record = json.load(f)
    mapping = mapping_record["mapping"]
    grouped_mapping = _group_mapping(mapping)

    model = BehaviorModel(MODEL_CONFIG)
    model.load_state_dict(init_state)
    model.train()
    replicated_names = sorted(replicated_tensor_names(model, MODEL_CONFIG))

    train_by_id = {s["sample_id"]: s for s in data["train"]}
    encoded = {sid: torch.tensor(encode(s["text"]), dtype=torch.long) for sid, s in train_by_id.items()}

    logger = CommLogger(rank, world_size, os.path.join(run_dir, "comm_rank0.jsonl"),
                        append=bool(args.get("resume")))
    summary_path = os.path.join(run_dir, "run_summary.json")
    steps_path = os.path.join(run_dir, "steps.json")

    start_epoch, start_batch, global_step = 0, 0, 0
    summary = {
        "parallelism": world_size,
        "seed": SEED,
        "lr": lr,
        "epochs": epochs,
        "snapshot_hash": snapshot_hash,
        "plan_hash": plan["plan_hash"],
        "rounds": [],
        "final": None,
        "params_sha256": None,
    }
    step_records = []
    resumed_from = None

    if args.get("resume"):
        ckpt_path = latest_checkpoint(os.path.join(run_dir, "checkpoints"))
        if ckpt_path is None:
            raise FileNotFoundError("未找到可续训的检查点")
        ckpt = load_checkpoint(ckpt_path)
        rebuilt = reassemble(ckpt["shards"], ckpt["mapping"])
        state = {k: v.clone() for k, v in model.state_dict().items()}
        state.update(rebuilt)
        state.update(ckpt["replicated"])
        model.load_state_dict(state)
        cursor = ckpt["cursor"]
        start_epoch, start_batch, global_step = cursor["epoch"], cursor["next_batch"], cursor["global_step"]
        resumed_from = {"checkpoint": os.path.basename(ckpt_path), "cursor": dict(cursor)}
        if rank == 0 and os.path.exists(summary_path):
            with open(summary_path, encoding="utf-8") as f:
                old = json.load(f)
            summary["rounds"] = [r for r in old["rounds"] if r["round"] < start_epoch]
        if rank == 0 and os.path.exists(steps_path):
            with open(steps_path, encoding="utf-8") as f:
                step_records = json.load(f)

    done_steps = {r["global_step"] for r in step_records if r["status"] == "reduced"}

    for epoch in range(start_epoch, epochs):
        first_batch = start_batch if epoch == start_epoch else 0
        epoch_loss, epoch_steps = 0.0, 0
        t0 = time.perf_counter()
        for batch in batches:
            if batch["tp_order"] < first_batch:
                continue
            ids = torch.stack([encoded[sid] for sid in batch["sample_ids"]])
            g_labels = torch.tensor([train_by_id[sid]["group_label"] for sid in batch["sample_ids"]])
            i_labels = torch.tensor([train_by_id[sid]["individual_label"] for sid in batch["sample_ids"]])

            g_logits, i_logits = model(ids)
            loss = F.cross_entropy(g_logits, g_labels) + F.cross_entropy(i_logits, i_labels)
            model.zero_grad()
            loss.backward()

            if fault_at_step is not None and global_step == fault_at_step:
                logger.log(epoch, global_step, "*", -1, -1, None, 0, 0.0, status="interrupted")
                if rank == 0:
                    step_records.append({"global_step": global_step, "round": epoch, "status": "interrupted"})
                    _write_json(steps_path, step_records)
                    _write_json(summary_path, summary)
                destroy_process_group()
                os._exit(FAULT_EXIT_CODE)

            _sync_gradients(model, grouped_mapping, replicated_names, world_size, logger, epoch, global_step)
            with torch.no_grad():
                for p in model.parameters():
                    p -= lr * p.grad

            status = "redone-after-resume" if global_step in done_steps else "reduced"
            if rank == 0:
                step_records.append({"global_step": global_step, "round": epoch, "status": status})
            epoch_loss += loss.item()
            epoch_steps += 1
            global_step += 1

        elapsed = time.perf_counter() - t0
        if rank == 0:
            comm_events = [e for e in logger.events if e["round"] == epoch and e["status"] == "ok"]
            summary["rounds"].append({
                "round": epoch,
                "loss": epoch_loss / max(epoch_steps, 1),
                "throughput_sps": (epoch_steps * plan["batch_size"]) / max(elapsed, 1e-9),
                "comm_ms": sum(e["ms"] for e in comm_events),
                "comm_bytes": sum(e["bytes"] for e in comm_events),
                "comm_ops": len(comm_events),
            })
            _write_json(steps_path, step_records)
            _write_json(summary_path, summary)
            shards = {}
            for entry in mapping:
                p = dict(model.named_parameters())[entry["tensor"]]
                s, e = entry["offset"]
                slc = (p[entry["offset"][0]:entry["offset"][1]] if entry["axis"] == 0
                       else p[:, s:e]).detach().clone()
                shards.setdefault(entry["rank"], {})[entry["tensor"]] = slc
            save_checkpoint(
                os.path.join(run_dir, "checkpoints", f"ckpt_epoch{epoch}.pt"),
                shards=shards,
                replicated={n: dict(model.named_parameters())[n].detach().clone()
                            for n in replicated_names},
                mapping=mapping,
                cursor={"epoch": epoch + 1, "next_batch": 0, "global_step": global_step},
                comm_events=[e for e in logger.events if e["round"] == epoch],
                meta={"parallelism": world_size, "seed": SEED, "snapshot_hash": snapshot_hash,
                      "plan_hash": plan["plan_hash"], "epoch": epoch, "global_step": global_step},
            )
        start_batch = 0

    if rank == 0:
        group_acc, indiv_acc = _evaluate(model, data["test"])
        final_state = {k: v.detach().clone() for k, v in model.state_dict().items()}
        torch.save(final_state, os.path.join(run_dir, "final_state.pt"))
        summary["final"] = {"group_acc": group_acc, "individual_acc": indiv_acc}
        summary["params_sha256"] = state_dict_hash(final_state)
        if resumed_from:
            summary["resumed_from"] = resumed_from
        _write_json(summary_path, summary)


def run_training(parallelism, data_dir, snapshot_path, mapping_path, run_dir,
                 epochs=None, lr=None, fault_at_step=None, resume=False):
    epochs = epochs or TRAIN_CONFIG["epochs"]
    lr = lr or TRAIN_CONFIG["lr"]
    os.makedirs(run_dir, exist_ok=True)
    port = find_free_port()
    args = {
        "run_dir": run_dir,
        "data_dir": data_dir,
        "snapshot_path": snapshot_path,
        "mapping_path": mapping_path,
        "epochs": epochs,
        "lr": lr,
        "fault_at_step": fault_at_step,
        "resume": resume,
    }
    try:
        mp.spawn(_worker, args=(parallelism, port, args), nprocs=parallelism, join=True)
    except mp.ProcessExitedException as exc:
        if fault_at_step is not None:
            raise FaultInjected(str(exc))
        raise
