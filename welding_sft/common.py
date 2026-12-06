"""公共工具：配置加载、JSON 读写、固定种子。"""

import json
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
OUTPUT_DIR = ROOT / "outputs"

IGNORE_INDEX = -100
PAD_TOKEN = "<pad>"
BOS_TOKEN = "<bos>"
EOS_TOKEN = "<eos>"

E_GRAD = 3  # 非有限梯度的退出码


def load_schedule(path=None):
    path = Path(path) if path else DATA_DIR / "train_schedule.json"
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def load_corpus(path=None):
    path = Path(path) if path else DATA_DIR / "welding_sft_corpus.jsonl"
    rows = []
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def read_json(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def write_json(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")


def make_rng(seed, *salts):
    """由基础种子与盐值派生确定性随机源。"""
    seq = np.random.SeedSequence([int(seed), *[int(s) for s in salts]])
    return np.random.default_rng(seq)
