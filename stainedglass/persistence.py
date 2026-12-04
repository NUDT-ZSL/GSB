"""SQLite 轮次持久化（仅使用标准库 sqlite3）。

每个轮次对应一组铅条宽度/视点方案，色片拼接参数、面积与亮度账目、
视点合成摘要、遮挡冲突、可见性与待复核清单分别入库，供跨轮次对照。
诊断视图的完整像素数组以确定性 ``.npz`` 落盘，库内保存文件路径。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path


SCHEMA = """
CREATE TABLE IF NOT EXISTS rounds (
    round_id TEXT PRIMARY KEY,
    lead_width REAL NOT NULL,
    cell_size REAL NOT NULL,
    layer_spacing REAL NOT NULL,
    seam_jump_threshold REAL NOT NULL,
    neighborhood_dev_threshold REAL NOT NULL,
    flux_loss_threshold REAL NOT NULL,
    piece_count INTEGER NOT NULL,
    total_flux_pre REAL NOT NULL,
    total_flux_post REAL NOT NULL,
    total_compensation REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS pieces (
    round_id TEXT NOT NULL,
    piece_id TEXT NOT NULL,
    install_layer INTEGER NOT NULL,
    thickness_mm REAL NOT NULL,
    refractive_index REAL NOT NULL,
    gross_area REAL NOT NULL,
    raster_area REAL NOT NULL,
    lead_area REAL NOT NULL,
    overlapped_area REAL NOT NULL,
    effective_area_pre REAL NOT NULL,
    effective_area REAL NOT NULL,
    intrinsic_luminance REAL NOT NULL,
    flux_pre REAL NOT NULL,
    flux_post REAL NOT NULL,
    lead_compensation REAL NOT NULL,
    rgb_r REAL NOT NULL,
    rgb_g REAL NOT NULL,
    rgb_b REAL NOT NULL,
    PRIMARY KEY (round_id, piece_id)
);
CREATE TABLE IF NOT EXISTS seams (
    round_id TEXT NOT NULL,
    seam_id TEXT NOT NULL,
    piece_a TEXT NOT NULL,
    piece_b TEXT NOT NULL,
    length REAL NOT NULL,
    jump REAL NOT NULL,
    exceeds INTEGER NOT NULL,
    PRIMARY KEY (round_id, seam_id)
);
CREATE TABLE IF NOT EXISTS overlaps (
    round_id TEXT NOT NULL,
    front_id TEXT NOT NULL,
    back_id TEXT NOT NULL,
    front_layer INTEGER NOT NULL,
    back_layer INTEGER NOT NULL,
    overlapped_area REAL NOT NULL,
    PRIMARY KEY (round_id, front_id, back_id)
);
CREATE TABLE IF NOT EXISTS views (
    round_id TEXT NOT NULL,
    view_id TEXT NOT NULL,
    width_px INTEGER NOT NULL,
    height_px INTEGER NOT NULL,
    rays_hit INTEGER NOT NULL,
    rays_lead INTEGER NOT NULL,
    rays_gap INTEGER NOT NULL,
    conflict_count INTEGER NOT NULL,
    npz_path TEXT NOT NULL,
    PRIMARY KEY (round_id, view_id)
);
CREATE TABLE IF NOT EXISTS conflicts (
    round_id TEXT NOT NULL,
    view_id TEXT NOT NULL,
    pixel_x INTEGER NOT NULL,
    pixel_y INTEGER NOT NULL,
    winner_id TEXT NOT NULL,
    loser_ids TEXT NOT NULL,
    depth_gap REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS visibility (
    round_id TEXT NOT NULL,
    view_id TEXT NOT NULL,
    piece_id TEXT NOT NULL,
    state TEXT NOT NULL,
    footprint_px INTEGER NOT NULL,
    visible_px INTEGER NOT NULL,
    visible_ratio REAL NOT NULL,
    front_chain TEXT NOT NULL,
    PRIMARY KEY (round_id, view_id, piece_id)
);
CREATE TABLE IF NOT EXISTS review_items (
    round_id TEXT NOT NULL,
    piece_id TEXT NOT NULL,
    source TEXT NOT NULL,
    deviation REAL NOT NULL,
    view_id TEXT NOT NULL,
    detail TEXT NOT NULL,
    PRIMARY KEY (round_id, piece_id, view_id)
);
CREATE TABLE IF NOT EXISTS parse_errors (
    round_id TEXT NOT NULL,
    piece_id TEXT NOT NULL,
    code TEXT NOT NULL,
    detail TEXT NOT NULL
);
"""


def connect(db_path: str | Path) -> sqlite3.Connection:
    """打开（必要时创建）数据库并初始化表结构。"""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


def save_round(conn: sqlite3.Connection, round_id: str, bundle: dict, npz_paths: dict[str, str]) -> None:
    """把一轮完整结果写入数据库（同轮次重跑先清旧数据，保证可重复执行）。"""
    tables = [
        "rounds", "pieces", "seams", "overlaps", "views",
        "conflicts", "visibility", "review_items", "parse_errors",
    ]
    for table in tables:
        conn.execute(f"DELETE FROM {table} WHERE round_id = ?", (round_id,))

    conn.execute(
        "INSERT INTO rounds VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (
            round_id,
            bundle["lead_width"],
            bundle["cell_size"],
            bundle["layer_spacing"],
            bundle["seam_jump_threshold"],
            bundle["neighborhood_dev_threshold"],
            bundle["flux_loss_threshold"],
            bundle["piece_count"],
            bundle["total_flux_pre"],
            bundle["total_flux_post"],
            bundle["total_compensation"],
        ),
    )

    for row in bundle["piece_rows"]:
        conn.execute(
            "INSERT INTO pieces VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (round_id, *row),
        )
    for row in bundle["seam_rows"]:
        conn.execute("INSERT INTO seams VALUES (?,?,?,?,?,?,?)", (round_id, *row))
    for row in bundle["overlap_rows"]:
        conn.execute("INSERT INTO overlaps VALUES (?,?,?,?,?,?)", (round_id, *row))
    for row in bundle["view_rows"]:
        conn.execute("INSERT INTO views VALUES (?,?,?,?,?,?,?,?,?)", (round_id, *row, npz_paths[row[0]]))
    for row in bundle["conflict_rows"]:
        conn.execute("INSERT INTO conflicts VALUES (?,?,?,?,?,?,?)", (round_id, *row))
    for row in bundle["visibility_rows"]:
        conn.execute("INSERT INTO visibility VALUES (?,?,?,?,?,?,?,?)", (round_id, *row))
    for row in bundle["review_rows"]:
        conn.execute("INSERT INTO review_items VALUES (?,?,?,?,?,?)", (round_id, *row))
    for row in bundle["error_rows"]:
        conn.execute("INSERT INTO parse_errors VALUES (?,?,?,?)", (round_id, *row))
    conn.commit()


def list_rounds(conn: sqlite3.Connection) -> list[dict]:
    """列出全部轮次摘要。"""
    conn.row_factory = sqlite3.Row
    rows = conn.execute("SELECT * FROM rounds ORDER BY round_id").fetchall()
    return [dict(row) for row in rows]


def compare_rounds(conn: sqlite3.Connection, round_a: str, round_b: str) -> list[dict]:
    """跨轮次逐色片亮度/面积/补偿对照。"""
    conn.row_factory = sqlite3.Row
    sql = """
    SELECT a.piece_id AS piece_id,
           a.effective_area AS area_a,
           b.effective_area AS area_b,
           a.flux_post AS flux_a,
           b.flux_post AS flux_b,
           (a.flux_post - b.flux_post) AS flux_delta,
           (a.lead_area - b.lead_area) AS lead_area_delta
    FROM pieces a JOIN pieces b ON a.piece_id = b.piece_id
    WHERE a.round_id = ? AND b.round_id = ?
    ORDER BY a.piece_id
    """
    return [dict(row) for row in conn.execute(sql, (round_a, round_b)).fetchall()]
