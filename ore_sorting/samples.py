"""固定种子生成颗粒样本，并写入带坏数据行的 CSV 与代价矩阵配置。

样本特征带类别条件分布并注入噪声，使分类问题有一定难度但可学习；
另外故意写入缺列值、非有限值与越界标签行，供清洗环节验证业务错误码。
"""

import csv

import numpy as np

from . import config


# 每类的纹理/颜色均值与标准差（模拟不同矿物的表面与颜色差异）
TEXTURE_MEAN = np.array(
    [
        [2.2, 0.8, 0.85, 0.35, 0.25],   # 精矿
        [3.4, 1.6, 0.55, 0.45, 0.40],   # 中矿
        [4.8, 2.6, 0.35, 0.55, 0.55],   # 脉石
    ]
)
TEXTURE_STD = np.array(
    [
        [0.85, 0.55, 0.16, 0.14, 0.14],
        [0.95, 0.60, 0.18, 0.16, 0.16],
        [1.05, 0.65, 0.18, 0.18, 0.18],
    ]
)

# 每类的波段反射率均值，量纲差异大（可见光 0~1，短波红外数百，热红外数千）
BAND_MEAN = np.array(
    [
        [0.72, 0.55, 320.0, 2600.0],    # 精矿
        [0.50, 0.40, 210.0, 2350.0],    # 中矿
        [0.30, 0.22, 120.0, 2100.0],    # 脉石
    ]
)
BAND_STD = np.array(
    [
        [0.13, 0.12, 52.0, 280.0],
        [0.14, 0.13, 48.0, 290.0],
        [0.13, 0.11, 42.0, 300.0],
    ]
)

# 化验品位区间（%），精矿高、中矿中、脉石低
GRADE_RANGE = np.array([[58.0, 72.0], [28.0, 45.0], [3.0, 15.0]])


def _sample_block(rng, label, n):
    """生成单个类别的 n 条样本块。"""
    texture = rng.normal(TEXTURE_MEAN[label], TEXTURE_STD[label], size=(n, 5))
    bands = rng.normal(BAND_MEAN[label], BAND_STD[label], size=(n, 4))
    bands = np.clip(bands, 0.0, None)
    low, high = GRADE_RANGE[label]
    grade = rng.uniform(low, high, size=n)
    # 注入与类别无关的共享测量噪声，制造现实中的类间重叠，
    # 使准确率最优与代价最优的决策边界出现可观察的差异。
    texture += rng.normal(0.0, 0.35, size=texture.shape)
    band_noise = rng.normal(0.0, 1.0, size=bands.shape)
    band_noise[:, 0:2] *= 0.08
    band_noise[:, 2] *= 35.0
    band_noise[:, 3] *= 200.0
    bands = np.clip(bands + band_noise, 0.0, None)
    return texture, bands, grade


def generate_particles(n_per_class=(500, 330, 250), seed=config.SEED, n_bad=6):
    """生成颗粒样本记录列表（dict 行）与标签数组。

    返回 (rows, labels, ids)。坏数据行混入 rows 末尾，标签为 None。
    """
    rng = np.random.default_rng(seed)
    rows = []
    labels = []
    seq = 0
    for label, count in enumerate(n_per_class):
        texture, bands, grade = _sample_block(rng, label, count)
        for i in range(count):
            seq += 1
            row = {
                config.ID_COL: f"P{seq:06d}",
                "texture_roughness": texture[i, 0],
                "texture_grain": texture[i, 1],
                "color_r": texture[i, 2],
                "color_g": texture[i, 3],
                "color_b": texture[i, 4],
                "band_vis": bands[i, 0],
                "band_nir": bands[i, 1],
                "band_swir": bands[i, 2],
                "band_tir": bands[i, 3],
                config.GRADE_COL: grade[i],
                config.LABEL_COL: label,
            }
            rows.append(row)
            labels.append(label)

    # 固定顺序的坏数据行，覆盖三类业务错误码
    bad_rows = _build_bad_rows(seq, rng)
    rows.extend(bad_rows[:n_bad])
    return rows, np.array(labels, dtype=int), [r[config.ID_COL] for r in rows]


def _build_bad_rows(seq, rng):
    """构造坏数据行：缺失值、非有限值、标签越界。"""
    base, _, _ = _sample_block(rng, 0, 6)
    band, _, _ = _sample_block(rng, 0, 6)
    bad = []

    row = _good_row(seq + 1, base[0], band[0], 0)
    row["color_r"] = ""  # 缺失值 -> E1002
    bad.append(row)

    row = _good_row(seq + 2, base[1], band[1], 1)
    row["band_swir"] = "nan"  # 非有限 -> E1002
    bad.append(row)

    row = _good_row(seq + 3, base[2], band[2], 2)
    row["band_tir"] = "inf"  # 非有限 -> E1002
    bad.append(row)

    row = _good_row(seq + 4, base[3], band[3], 0)
    row[config.LABEL_COL] = 5  # 越界 -> E1003
    bad.append(row)

    row = _good_row(seq + 5, base[4], band[4], 1)
    row[config.LABEL_COL] = -1  # 越界 -> E1003
    bad.append(row)

    row = _good_row(seq + 6, base[5], band[5], 2)
    row["texture_grain"] = ""  # 缺失 -> E1002
    bad.append(row)
    return bad


def _good_row(pid, texture, bands, label):
    return {
        config.ID_COL: f"B{pid:06d}",
        "texture_roughness": texture[0],
        "texture_grain": texture[1],
        "color_r": texture[2],
        "color_g": texture[3],
        "color_b": texture[4],
        "band_vis": bands[0],
        "band_nir": bands[1],
        "band_swir": bands[2],
        "band_tir": bands[3],
        config.GRADE_COL: 0.0,
        config.LABEL_COL: label,
    }


def write_sample_csv(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=config.REQUIRED_COLS)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def write_cost_config(path, cost_matrix):
    """把代价矩阵写成可读 JSON 配置。"""
    from .table import write_json

    payload = {
        "class_order": list(config.CLASSES),
        "class_order_cn": list(config.CLASS_CN),
        "cost_matrix": cost_matrix.tolist(),
        "meaning": {
            "concentrate_to_gangue": "精矿流失成本",
            "gangue_to_concentrate": "脉石混入精矿成本",
        },
    }
    write_json(path, payload)


def generate_scenario_particles(gangue_ratio, n, seed):
    """供场景检验使用的人工样本，按指定脉石占比生成。"""
    rng = np.random.default_rng(seed)
    n_gangue = int(round(n * gangue_ratio))
    n_rest = n - n_gangue
    n_conc = n_rest // 2
    n_mid = n_rest - n_conc
    rows = []
    labels = []
    seq = 0
    for label, count in ((0, n_conc), (1, n_mid), (2, n_gangue)):
        texture, bands, grade = _sample_block(rng, label, count)
        for i in range(count):
            seq += 1
            rows.append(
                {
                    config.ID_COL: f"S{seq:06d}",
                    "texture_roughness": texture[i, 0],
                    "texture_grain": texture[i, 1],
                    "color_r": texture[i, 2],
                    "color_g": texture[i, 3],
                    "color_b": texture[i, 4],
                    "band_vis": bands[i, 0],
                    "band_nir": bands[i, 1],
                    "band_swir": bands[i, 2],
                    "band_tir": bands[i, 3],
                    config.GRADE_COL: grade[i],
                    config.LABEL_COL: label,
                }
            )
            labels.append(label)
    return rows, np.array(labels, dtype=int)
