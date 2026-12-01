"""固定种子的发酵批次数据生成器。

生成三类文本资产到工作目录：

* ``curves/Bxxx.txt``：批次温度曲线（每行 采样秒,温度），采样点数不等；
* ``ratings.csv``：初始已评定批次的感官品质等级；
* ``heldout.csv``：固定预留、全程不参与训练的留出批次及真实等级。

另写 ``truth.csv`` / ``manifest.json`` 作为组件内部留档（真实等级与
人工构造标记），供验收核对，不参与选样过程。
"""

import json
import os

import numpy as np

from .config import Config

GRADE_NAMES = ("优", "良", "差")


def _template(grade: int, t: np.ndarray) -> np.ndarray:
    """三个品质等级的典型发酵温度轨迹（t 取 0~1）。"""
    if grade == 0:  # 优：升温温和、峰值低
        return 32.0 + 5.0 * np.sin(np.pi * t) - 2.0 * t
    if grade == 1:  # 良：峰值居中
        return 28.0 + 14.0 * np.sin(np.pi * t) - 4.0 * t
    # 差：峰值高且带二次波动
    return 24.0 + 22.0 * np.sin(np.pi * t) + 2.0 * np.sin(3 * np.pi * t) - 6.0 * t


def _normal_curve(rng: np.random.Generator, grade: int, n_points: int) -> np.ndarray:
    t = np.linspace(0.0, 1.0, n_points)
    values = _template(grade, t) + rng.normal(0.0, 1.6) + rng.normal(0.0, 0.9, n_points)
    return np.round(values, 2)


def _hard_curve(rng: np.random.Generator, grade: int, n_points: int) -> np.ndarray:
    """相邻等级模板的近似等权混合，判别边界上的真实高不确定批次。"""
    neighbor = grade + 1 if grade < 2 else grade - 1
    alpha = float(rng.uniform(0.42, 0.58))
    t = np.linspace(0.0, 1.0, n_points)
    values = (1 - alpha) * _template(grade, t) + alpha * _template(neighbor, t)
    values += rng.normal(0.0, 0.55, n_points)
    return np.round(values, 2)


def _write_curve_file(path: str, batch_id: str, times: np.ndarray,
                      values: np.ndarray, invalid_kind: str | None) -> None:
    lines = [f"# batch_id={batch_id}", "# sampling_seconds,temperature_c"]
    n = len(values)
    missing_idx = outlier_idx = -1
    if invalid_kind == "missing":
        missing_idx = n // 3
    elif invalid_kind == "out_of_range":
        outlier_idx = (2 * n) // 3
    elif invalid_kind == "both":
        missing_idx, outlier_idx = n // 3, (2 * n) // 3
    for i in range(n):
        if i == missing_idx:
            lines.append(f"{times[i]:.4f},")
        elif i == outlier_idx:
            lines.append(f"{times[i]:.4f},72.40")
        else:
            lines.append(f"{times[i]:.4f},{values[i]:.2f}")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def generate_dataset(workdir: str, config: Config, force: bool = False) -> dict:
    """按固定种子生成整套批次数据，返回 manifest（含批次元信息）。"""
    curves_dir = os.path.join(workdir, "curves")
    manifest_path = os.path.join(workdir, "manifest.json")
    if os.path.exists(manifest_path) and not force:
        with open(manifest_path, encoding="utf-8") as fh:
            return json.load(fh)

    os.makedirs(curves_dir, exist_ok=True)
    rng = np.random.default_rng(config.seed)
    n = config.n_batches
    ids = [f"B{i + 1:03d}" for i in range(n)]

    # —— 阶段一：等级、角色与人工构造标记 ——
    grades = rng.permutation(np.repeat(np.arange(3, dtype=int), n // 3))
    roles = np.array(["candidate"] * n, dtype=object)
    markers = np.array(["normal"] * n, dtype=object)
    cluster_id = np.full(n, -1, dtype=int)

    heldout_ids, labeled_ids, candidate_ids = [], [], []
    per_held = config.n_heldout // 3
    per_labeled = config.n_labeled // 3
    hard_per_grade_heldout = max(1, config.n_heldout_hard // 3)
    for grade in range(3):
        idx = np.where(grades == grade)[0]
        held, labeled = idx[:per_held], idx[per_held:per_held + per_labeled]
        candidate = idx[per_held + per_labeled:]
        roles[held] = "heldout"
        roles[labeled] = "labeled"
        heldout_ids.extend(ids[i] for i in held)
        labeled_ids.extend(ids[i] for i in labeled)
        candidate_ids.extend(ids[i] for i in candidate)

    candidate_idx = np.array([ids.index(bid) for bid in candidate_ids])
    used: set[int] = set()

    def pick(pool: np.ndarray, k: int) -> list[int]:
        avail = np.array([i for i in pool if i not in used])
        chosen = list(rng.choice(avail, size=min(k, len(avail)), replace=False))
        used.update(chosen)
        return chosen

    cluster_anchor: dict[int, int] = {}
    cluster_members: dict[int, list[int]] = {}
    for cluster in range(config.n_duplicate_clusters):
        grade = cluster % 3
        pool = np.array([i for i in candidate_idx if grades[i] == grade])
        members = pick(pool, config.duplicates_per_cluster)
        cluster_members[cluster] = members
        cluster_anchor[cluster] = members[0]
        for i in members:
            markers[i] = "duplicate"
            cluster_id[i] = cluster

    # 边界混合批次：一部分固定进留出集（让准确率曲线有爬升空间），
    # 其余进入候选池作为“真实高不确定”待选批次。
    hard_idx: list[int] = []
    for grade in range(3):
        grade_candidates = np.array([i for i in candidate_idx
                                     if grades[i] == grade])
        hard_idx.extend(pick(grade_candidates,
                             config.n_hard_candidate // 3))
        grade_held = np.array([ids.index(b) for b in heldout_ids
                               if grades[ids.index(b)] == grade])
        for i in pick(grade_held, hard_per_grade_heldout):
            markers[i] = "hard"
            hard_idx.append(i)
    for i in hard_idx:
        if markers[i] != "hard":
            markers[i] = "hard"

    invalid_idx = pick(candidate_idx, config.n_invalid)
    invalid_kinds = ["missing", "out_of_range", "both"]

    # —— 阶段二：生成每条曲线的温度数组（锚点先于簇成员） ——
    point_counts: dict[str, int] = {}
    temperature: dict[int, np.ndarray] = {}
    times: dict[int, np.ndarray] = {}
    anchors_first = sorted(set(cluster_anchor.values()))
    for i in anchors_first:
        n_points = int(rng.integers(18, 31))
        point_counts[ids[i]] = n_points
        temperature[i] = _normal_curve(rng, int(grades[i]), n_points)
        times[i] = np.linspace(0.0, 1.0, n_points)

    for i in range(n):
        if i in temperature:  # 重复簇锚点已在上面生成
            continue
        n_points = int(rng.integers(18, 31))
        point_counts[ids[i]] = n_points
        t = np.linspace(0.0, 1.0, n_points)
        times[i] = t
        if markers[i] == "hard":
            temperature[i] = _hard_curve(rng, int(grades[i]), n_points)
        elif markers[i] == "duplicate":
            cluster = int(cluster_id[i])
            anchor = cluster_anchor[cluster]
            anchor_t = np.linspace(0.0, 1.0, point_counts[ids[anchor]])
            temperature[i] = np.round(
                np.interp(t, anchor_t, temperature[anchor])
                + rng.normal(0.0, 0.12, n_points), 2)
        else:
            temperature[i] = _normal_curve(rng, int(grades[i]), n_points)

    # —— 阶段三：写文本文件，缺陷批次注入缺失/越界点 ——
    invalid_kind_of: dict[int, str] = {}
    for order, i in enumerate(invalid_idx):
        markers[i] = "invalid"
        invalid_kind_of[i] = invalid_kinds[order % len(invalid_kinds)]

    for i, bid in enumerate(ids):
        _write_curve_file(
            os.path.join(curves_dir, f"{bid}.txt"), bid,
            times[i], temperature[i], invalid_kind_of.get(i))

    def grade_of(bid: str) -> str:
        return GRADE_NAMES[int(grades[ids.index(bid)])]

    ratings_path = os.path.join(workdir, "ratings.csv")
    with open(ratings_path, "w", encoding="utf-8") as fh:
        fh.write("batch_id,grade\n")
        for bid in labeled_ids:
            fh.write(f"{bid},{grade_of(bid)}\n")

    heldout_path = os.path.join(workdir, "heldout.csv")
    with open(heldout_path, "w", encoding="utf-8") as fh:
        fh.write("batch_id,grade\n")
        for bid in heldout_ids:
            fh.write(f"{bid},{grade_of(bid)}\n")

    records = [{
        "batch_id": ids[i],
        "true_grade": GRADE_NAMES[int(grades[i])],
        "role": str(roles[i]),
        "marker": str(markers[i]),
        "cluster": int(cluster_id[i]),
        "n_points": point_counts[ids[i]],
    } for i in range(n)]

    truth_path = os.path.join(workdir, "truth.csv")
    with open(truth_path, "w", encoding="utf-8") as fh:
        fh.write("batch_id,true_grade,role,marker,cluster,n_points\n")
        for rec in records:
            fh.write(",".join(str(rec[k]) for k in
                              ("batch_id", "true_grade", "role", "marker",
                               "cluster", "n_points")) + "\n")

    manifest = {
        "config": config.to_dict(),
        "grade_names": list(GRADE_NAMES),
        "curves_dir": curves_dir,
        "ratings_path": ratings_path,
        "heldout_path": heldout_path,
        "truth_path": truth_path,
        "records": records,
        "point_counts": point_counts,
        "hard_ids": [r["batch_id"] for r in records if r["marker"] == "hard"],
        "invalid_ids": [r["batch_id"] for r in records if r["marker"] == "invalid"],
        "duplicate_clusters": {
            str(c): [r["batch_id"] for r in records
                     if r["cluster"] == c]
            for c in range(config.n_duplicate_clusters)
        },
    }
    with open(manifest_path, "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=2)
    return manifest
