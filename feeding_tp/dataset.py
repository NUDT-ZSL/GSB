"""摄食行为指令样本集生成与 (群体行为, 个体行为) 二维分层批次划分。"""

import hashlib
import json
import os
import random

from .config import MODEL_CONFIG, SEED, TRAIN_CONFIG

FARMS = ["F01", "F02", "F03", "F04", "F05", "F06"]
GROUP_LABELS = ["集群采食", "集中饮水", "安静反刍", "争食躁动"]
INDIVIDUAL_LABELS = ["正常采食", "挑食", "拒食", "暴食"]
TIME_SLOTS = ["清晨", "正午", "傍晚", "夜间"]
TROUGHS = ["S1", "S2", "S3", "S4"]

FIXED_TOKENS = ["<pad>", "牧场", "群体信号", "个体信号", "时段", "槽位", "请识别摄食行为"]
VOCAB_TOKENS = FIXED_TOKENS + FARMS + GROUP_LABELS + INDIVIDUAL_LABELS + TIME_SLOTS + TROUGHS
VOCAB = {tok: idx for idx, tok in enumerate(VOCAB_TOKENS)}
assert len(VOCAB) == MODEL_CONFIG["vocab_size"], f"词表大小与模型配置不符: {len(VOCAB)}"

MAX_LEN = MODEL_CONFIG["max_len"]


def _build_text(farm, group, indiv, slot, trough):
    tokens = [
        "牧场", farm, "群体信号", group, "个体信号", indiv,
        "时段", slot, "槽位", trough, "请识别摄食行为",
    ]
    return " ".join(tokens)


def encode(text):
    ids = [VOCAB[tok] for tok in text.split()]
    ids = ids[:MAX_LEN]
    ids += [VOCAB["<pad>"]] * (MAX_LEN - len(ids))
    return ids


def generate_samples(n_samples, seed=SEED):
    """按固定规则生成样本：信号词唯一决定两级标签，其余字段为干扰变化。"""
    rng = random.Random(seed)
    strata = [(g, i) for g in range(len(GROUP_LABELS)) for i in range(len(INDIVIDUAL_LABELS))]
    per_stratum = n_samples // len(strata)
    remainder = n_samples - per_stratum * len(strata)
    plan = []
    for s_idx, pair in enumerate(strata):
        count = per_stratum + (1 if s_idx < remainder else 0)
        plan.extend([pair] * count)
    rng.shuffle(plan)
    samples = []
    for sid, (g, i) in enumerate(plan):
        farm = FARMS[rng.randrange(len(FARMS))]
        slot = TIME_SLOTS[rng.randrange(len(TIME_SLOTS))]
        trough = TROUGHS[rng.randrange(len(TROUGHS))]
        text = _build_text(farm, GROUP_LABELS[g], INDIVIDUAL_LABELS[i], slot, trough)
        samples.append({
            "sample_id": sid,
            "farm": farm,
            "group_label": g,
            "individual_label": i,
            "text": text,
        })
    return samples


def build_stratified_batches(samples, batch_size):
    """二维分层批次划分：按 (群体标签, 个体标签) 分层，轮询各层填满批次。

    每个批次记录样本编号、分层键与张量并行切分消费顺序(tp_order)。
    """
    queues = {}
    for sample in samples:
        key = (sample["group_label"], sample["individual_label"])
        queues.setdefault(key, []).append(sample["sample_id"])
    strata_keys = sorted(queues.keys())
    batches = []
    remaining = sum(len(q) for q in queues.values())
    while remaining > 0:
        batch_ids, batch_keys = [], []
        progressed = True
        while len(batch_ids) < batch_size and progressed and remaining > 0:
            progressed = False
            for key in strata_keys:
                if len(batch_ids) >= batch_size:
                    break
                if queues[key]:
                    batch_ids.append(queues[key].pop(0))
                    batch_keys.append(list(key))
                    remaining -= 1
                    progressed = True
        batches.append({
            "batch_id": len(batches),
            "tp_order": len(batches),
            "sample_ids": batch_ids,
            "stratum_keys": batch_keys,
        })
    return batches


def _canonical_hash(obj):
    blob = json.dumps(obj, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def prepare_dataset(outdir, n_train=None, n_test=None, batch_size=None, seed=SEED):
    n_train = n_train or TRAIN_CONFIG["n_train"]
    n_test = n_test or TRAIN_CONFIG["n_test"]
    batch_size = batch_size or TRAIN_CONFIG["batch_size"]
    os.makedirs(outdir, exist_ok=True)

    train_samples = generate_samples(n_train, seed=seed)
    test_samples = generate_samples(n_test, seed=seed + 1)
    batches = build_stratified_batches(train_samples, batch_size)

    plan = {
        "seed": seed,
        "batch_size": batch_size,
        "n_train": n_train,
        "batches": batches,
    }
    plan["plan_hash"] = _canonical_hash(batches)

    with open(os.path.join(outdir, "train_samples.jsonl"), "w", encoding="utf-8") as f:
        for s in train_samples:
            f.write(json.dumps(s, ensure_ascii=False) + "\n")
    with open(os.path.join(outdir, "test_samples.jsonl"), "w", encoding="utf-8") as f:
        for s in test_samples:
            f.write(json.dumps(s, ensure_ascii=False) + "\n")
    with open(os.path.join(outdir, "vocab.json"), "w", encoding="utf-8") as f:
        json.dump(VOCAB, f, ensure_ascii=False, indent=1)
    with open(os.path.join(outdir, "batch_plan.json"), "w", encoding="utf-8") as f:
        json.dump(plan, f, ensure_ascii=False, indent=1)
    return plan


def _read_jsonl(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def load_dataset(outdir):
    with open(os.path.join(outdir, "batch_plan.json"), encoding="utf-8") as f:
        plan = json.load(f)
    return {
        "train": _read_jsonl(os.path.join(outdir, "train_samples.jsonl")),
        "test": _read_jsonl(os.path.join(outdir, "test_samples.jsonl")),
        "plan": plan,
    }
