"""固定种子生成切片表、版本缓存表与作业 SQL。

数据刻意制造“同一版本谓词下切片稠密度差异极大”的特征：
每个版本在网格上有一个大小不同的空间聚簇，外加稀疏散点，
因此各版本 version_cache 的行数（稠密度）相差数倍。
"""

from __future__ import annotations

import json
import os
import sqlite3

import numpy as np

from . import config

SCHEMA_TILES = """
CREATE TABLE IF NOT EXISTS tiles (
    tile_id INTEGER PRIMARY KEY,
    x       INTEGER NOT NULL,
    y       INTEGER NOT NULL,
    geom_x  REAL NOT NULL,
    geom_y  REAL NOT NULL
);
"""

SCHEMA_CACHE = """
CREATE TABLE IF NOT EXISTS version_cache (
    version_id INTEGER NOT NULL,
    tile_id    INTEGER NOT NULL,
    version_no INTEGER NOT NULL,
    density    REAL NOT NULL,
    PRIMARY KEY (version_id, tile_id)
);
"""

JOB_SQL_TEMPLATE = """SELECT t.tile_id,
       vc.version_id,
       vc.version_no,
       t.x,
       t.y,
       t.geom_x,
       t.geom_y
FROM tiles AS t
JOIN version_cache AS vc
  ON vc.tile_id = t.tile_id
WHERE t.x BETWEEN {x0} AND {x1}
  AND t.y BETWEEN {y0} AND {y1}
  AND vc.version_id = {version_id}
ORDER BY t.tile_id, vc.version_id;"""


def build_dataset(seed: int = config.SEED):
    """返回 (tiles 行, cache 行, 各版本覆盖布尔数组)，全部由种子确定性推导。"""
    rng = np.random.default_rng(seed)
    w, h = config.GRID_W, config.GRID_H
    tile_ids = np.arange(config.TILE_COUNT, dtype=np.int64)
    xs = tile_ids % w
    ys = tile_ids // w
    geom_x = xs * 100.0 + 50.0
    geom_y = ys * 100.0 + 50.0
    tile_rows = list(zip(tile_ids.tolist(), xs.tolist(), ys.tolist(),
                         geom_x.tolist(), geom_y.tolist()))

    cache_rows = []
    coverage = []
    for version_id in range(config.VERSION_COUNT):
        cx = int(rng.integers(0, w))
        cy = int(rng.integers(0, h))
        radius = int(rng.integers(6, 28))
        sparse_p = float(rng.uniform(0.02, 0.16))
        dist = np.sqrt((xs - cx) ** 2 + (ys - cy) ** 2)
        covered = (dist <= radius) | (rng.random(config.TILE_COUNT) < sparse_p)
        coverage.append(covered)
        covered_ids = tile_ids[covered]
        dens = rng.uniform(0.1, 1.0, size=covered_ids.size)
        version_no = version_id * 100 + 1
        for tile_id, density in zip(covered_ids.tolist(), dens.tolist()):
            cache_rows.append((version_id, int(tile_id), version_no, float(density)))
    return tile_rows, cache_rows, coverage


def write_database(db_path: str = config.DEFAULT_DB, seed: int = config.SEED):
    tile_rows, cache_rows, coverage = build_dataset(seed)
    if os.path.exists(db_path):
        os.remove(db_path)
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(SCHEMA_TILES + SCHEMA_CACHE)
        conn.executemany(
            "INSERT INTO tiles(tile_id,x,y,geom_x,geom_y) VALUES (?,?,?,?,?)",
            tile_rows,
        )
        conn.executemany(
            "INSERT INTO version_cache(version_id,tile_id,version_no,density) "
            "VALUES (?,?,?,?)",
            cache_rows,
        )
        conn.execute("CREATE INDEX idx_cache_tile ON version_cache(tile_id);")
        conn.execute("CREATE INDEX idx_cache_ver ON version_cache(version_id);")
        conn.commit()
    finally:
        conn.close()
    return tile_rows, cache_rows, coverage


def _actual_match(coverage, version_id, x0, x1, y0, y1):
    w = config.GRID_W
    covered = coverage[version_id]
    matched = 0
    for y in range(y0, y1 + 1):
        start = y * w + x0
        matched += int(covered[start:start + (x1 - x0 + 1)].sum())
    return matched


def build_jobs(coverage, seed: int = config.SEED):
    """生成作业 SQL 与每作业静态选择率假定。

    bias 取值：
      under  静态空间选择率被显著低估（实际 > 假定），用于验证切换且代价下降；
      ok     静态假定接近实际，期望不切换；
      over   静态空间选择率被高估，用于覆盖另一方向的偏离与原因归类。
    """
    rng = np.random.default_rng(seed + 7)
    w, h = config.GRID_W, config.GRID_H
    density = [int(c.sum()) for c in coverage]
    order_dense = np.argsort(density)[::-1]
    dense_versions = order_dense[: max(3, config.VERSION_COUNT // 2)].tolist()
    sparse_versions = order_dense[config.VERSION_COUNT // 2:].tolist()
    mean_density = float(np.mean(density))
    static_version_sel = mean_density / config.TILE_COUNT

    bias_cycle = ["under", "under", "ok", "over", "under", "ok",
                  "under", "over", "ok", "under", "over", "under"]
    jobs = []
    for job_idx in range(config.JOB_COUNT):
        bias = bias_cycle[job_idx % len(bias_cycle)]
        if bias == "under":
            # 大版本 + 足够大的盒子且匹配充分：静态低估时版本聚簇计划胜出，
            # 实际选择率升高后空间计划在扫描行与加权代价上都更优。
            version_id, x0, y0, x1, y1, matched = _pick_under_box(
                coverage, density, dense_versions, rng)
            n_version = density[version_id]
            box_tiles = (x1 - x0 + 1) * (y1 - y0 + 1)
            actual_spatial_sel = matched / n_version
            factor = float(rng.uniform(0.002, 0.008))
            static_spatial_sel = max(0.0005, actual_spatial_sel * factor)
        else:
            if bias == "over":
                version_id = int(sparse_versions[job_idx % len(sparse_versions)])
            else:
                version_id = int(rng.integers(0, config.VERSION_COUNT))
            box_w = int(rng.integers(18, 38))
            box_h = int(rng.integers(18, 38))
            x0 = int(rng.integers(0, w - box_w))
            y0 = int(rng.integers(0, h - box_h))
            x1, y1 = x0 + box_w - 1, y0 + box_h - 1
            box_tiles = box_w * box_h
            n_version = density[version_id]
            matched = _actual_match(coverage, version_id, x0, x1, y0, y1)
            actual_spatial_sel = matched / n_version if n_version else 0.0
            if bias == "over":
                factor = float(rng.uniform(2.2, 3.6))
                static_spatial_sel = min(0.95, actual_spatial_sel * factor)
            else:
                static_spatial_sel = actual_spatial_sel * float(
                    rng.uniform(0.92, 1.08))

        sql = JOB_SQL_TEMPLATE.format(
            x0=x0, x1=x1, y0=y0, y1=y1, version_id=version_id
        )
        jobs.append({
            "job_id": f"job_{job_idx:02d}",
            "sql": sql,
            "params": {
                "version_id": version_id,
                "x0": x0, "x1": x1, "y0": y0, "y1": y1,
            },
            "bias": bias,
            "static_assumptions": {
                "static_spatial_selectivity": round(static_spatial_sel, 6),
                "static_version_selectivity": round(static_version_sel, 6),
            },
            "actual_hint": {
                "version_cache_rows": n_version,
                "box_tile_rows": box_tiles,
                "matched_rows": matched,
                "actual_spatial_selectivity": round(actual_spatial_sel, 6),
            },
        })
    return jobs


def _pick_under_box(coverage, density, dense_versions, rng):
    """挑选满足低估切换条件的（版本, 盒子）组合。"""
    w, h = config.GRID_W, config.GRID_H
    for _ in range(200):
        version_id = int(dense_versions[rng.integers(0, len(dense_versions))])
        n_version = density[version_id]
        box_w = int(rng.integers(20, 32))
        box_h = int(rng.integers(20, 32))
        x0 = int(rng.integers(0, w - box_w))
        y0 = int(rng.integers(0, h - box_h))
        x1, y1 = x0 + box_w - 1, y0 + box_h - 1
        box_tiles = box_w * box_h
        matched = _actual_match(coverage, version_id, x0, x1, y0, y1)
        # 版本缓存行远多于盒子切片行，且盒子内匹配占比足够高：
        # 静态低估时版本聚簇计划胜出，实际选择率上来后空间计划更优，
        # 同时盒子跨多个批次以便在早期批次观测到偏离并切换。
        if n_version >= box_tiles * 3.2 and matched >= box_tiles * 0.8:
            return version_id, x0, y0, x1, y1, matched
    # 兜底：取最稠密版本与中心大盒。
    version_id = int(dense_versions[0])
    x0, y0 = 10, 10
    x1, y1 = 45, 45
    matched = _actual_match(coverage, version_id, x0, x1, y0, y1)
    return version_id, x0, y0, x1, y1, matched


def write_jobs(jobs, jobs_dir):
    os.makedirs(jobs_dir, exist_ok=True)
    sql_dir = os.path.join(jobs_dir, "sql")
    os.makedirs(sql_dir, exist_ok=True)
    for job in jobs:
        with open(os.path.join(sql_dir, f"{job['job_id']}.sql"), "w",
                  encoding="utf-8") as fh:
            fh.write(job["sql"] + "\n")
    with open(os.path.join(jobs_dir, "jobs.json"), "w", encoding="utf-8") as fh:
        json.dump(jobs, fh, ensure_ascii=False, indent=2)


def setup(work_dir: str = config.WORK_DIR, seed: int = config.SEED):
    db_path = os.path.join(work_dir, "map_tiles.db")
    jobs_dir = os.path.join(work_dir, "jobs")
    _, _, coverage = write_database(db_path, seed)
    jobs = build_jobs(coverage, seed)
    write_jobs(jobs, jobs_dir)
    return db_path, jobs


if __name__ == "__main__":
    path, generated_jobs = setup()
    print(f"database: {path}")
    print(f"jobs: {len(generated_jobs)} -> {os.path.join(config.WORK_DIR, 'jobs')}")
