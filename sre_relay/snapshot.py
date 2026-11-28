"""聚类与根因推演的快照持久化、版本校验与断点续算。"""

import hashlib
import json
import os

from . import config


def fingerprint(records):
    payload = json.dumps(records, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def write_snapshot(run_dir, state):
    os.makedirs(run_dir, exist_ok=True)
    path = os.path.join(run_dir, "snapshot.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(state, handle, ensure_ascii=False, indent=2, sort_keys=True)
    marker = os.path.join(run_dir, "checkpoint.done")
    with open(marker, "w", encoding="utf-8") as handle:
        handle.write(state["stage"])
    return path


def load_snapshot(run_dir):
    path = os.path.join(run_dir, "snapshot.json")
    marker = os.path.join(run_dir, "checkpoint.done")
    if not os.path.exists(path) or not os.path.exists(marker):
        return None
    with open(path, encoding="utf-8") as handle:
        state = json.load(handle)
    return state


def verify_snapshot(state, records):
    if state["generator_version"] != config.GENERATOR_VERSION:
        raise ValueError(
            f"快照生成端版本 {state['generator_version']} 与当前 {config.GENERATOR_VERSION} 不一致，拒绝续算")
    if state["input_fingerprint"] != fingerprint(records):
        raise ValueError("快照输入指纹与当前事件流不一致，拒绝续算")
    if state["seed"] != config.SEED:
        raise ValueError("快照种子与当前配置不一致，拒绝续算")


def initial_state(records):
    return {
        "generator_version": config.GENERATOR_VERSION,
        "seed": config.SEED,
        "input_fingerprint": fingerprint(records),
        "stage": "init",
        "merge_log": [],
        "stage_counts": {},
    }
