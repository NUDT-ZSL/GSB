"""全局常量：随机种子、模型结构、检查点版本标识。"""

SEED = 20261207

MODEL_CONFIG = {
    "vocab_size": 29,
    "d_model": 64,
    "n_heads": 4,
    "ffn_dim": 128,
    "n_layers": 2,
    "max_len": 16,
    "n_group_labels": 4,
    "n_individual_labels": 4,
}

TRAIN_CONFIG = {
    "batch_size": 32,
    "epochs": 3,
    "lr": 0.05,
    "n_train": 512,
    "n_test": 128,
}

# 检查点版本标识：加载时逐节比对，任一不一致即拒绝续训并报告差异位置。
CKPT_VERSION = {
    "format": "tpckpt",
    "major": 1,
    "minor": 0,
    "sections": {
        "meta": 1,
        "shards": 1,
        "replicated": 1,
        "mapping": 1,
        "cursor": 1,
        "comm_log": 1,
    },
}

LOSS_TOLERANCE = 1e-6
PARAM_TOLERANCE = 1e-6
