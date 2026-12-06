"""本地回环多进程 All-Reduce 通信：实测耗时并逐次记账。"""

import json
import os
import time

import torch
import torch.distributed as dist


def find_free_port():
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def init_process_group(rank, world_size, port):
    os.environ["MASTER_ADDR"] = "127.0.0.1"
    os.environ["MASTER_PORT"] = str(port)
    dist.init_process_group(backend="gloo", rank=rank, world_size=world_size)


def destroy_process_group():
    if dist.is_initialized():
        dist.destroy_process_group()


class CommLogger:
    """逐次记录 All-Reduce：数据量、参与卡集合、实测耗时、状态。"""

    def __init__(self, rank, world_size, log_path=None, append=False):
        self.rank = rank
        self.world_size = world_size
        self.log_path = log_path
        self.events = []
        if log_path and rank == 0 and not append:
            os.makedirs(os.path.dirname(log_path), exist_ok=True)
            open(log_path, "w", encoding="utf-8").close()

    def log(self, round_idx, step, tensor, shard_rank, axis, offset, nbytes, ms, status="ok"):
        if self.rank != 0:
            return
        event = {
            "round": round_idx,
            "step": step,
            "tensor": tensor,
            "shard_rank": shard_rank,
            "axis": axis,
            "offset": offset,
            "bytes": nbytes,
            "ranks": list(range(self.world_size)),
            "ms": ms,
            "status": status,
        }
        self.events.append(event)
        if self.log_path:
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(event, ensure_ascii=False) + "\n")


def timed_all_reduce(tensor, logger, round_idx, step, tensor_name, shard_rank, axis, offset):
    """对梯度分片做 All-Reduce 求和并实测耗时，返回归约后的张量。"""
    payload = tensor.contiguous()
    start = time.perf_counter()
    dist.all_reduce(payload, op=dist.ReduceOp.SUM)
    ms = (time.perf_counter() - start) * 1000.0
    logger.log(round_idx, step, tensor_name, shard_rank, axis, offset,
               payload.numel() * payload.element_size(), ms)
    return payload


def summarize_comm(events):
    """按轮次与层名汇总通信开销统计。"""
    per_round = {}
    for ev in events:
        rnd = per_round.setdefault(ev["round"], {"bytes": 0, "ms": 0.0, "ops": 0, "layers": {}})
        rnd["bytes"] += ev["bytes"]
        rnd["ms"] += ev["ms"]
        rnd["ops"] += 1
        layer = rnd["layers"].setdefault(ev["tensor"], {"bytes": 0, "ms": 0.0, "ops": 0})
        layer["bytes"] += ev["bytes"]
        layer["ms"] += ev["ms"]
        layer["ops"] += 1
    return per_round


def reference_step_bytes(cfg, parallelism, replicated_sizes):
    """独立参考：由切分规则推算单步 All-Reduce 负载字节数（用于核对通信量统计）。"""
    from .model import sharded_tensor_spec
    from .sharding import _axis_bounds

    total = 0
    shapes = {
        "qkv": (3 * cfg["d_model"], cfg["d_model"]),
        "o": (cfg["d_model"], cfg["d_model"]),
        "w1": (cfg["ffn_dim"], cfg["d_model"]),
        "w2": (cfg["d_model"], cfg["ffn_dim"]),
    }
    for name, axis, _kind in sharded_tensor_spec(cfg):
        key = name.split(".")[2]
        shape = shapes[key]
        for start, end in _axis_bounds(shape[axis], parallelism):
            numel = (end - start) * shape[1 - axis]
            total += numel * 4
    for numel in replicated_sizes:
        total += numel * 4
    return total
