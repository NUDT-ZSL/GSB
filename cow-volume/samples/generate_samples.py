"""生成全部固定样本文件（仅标准库）。

运行：python3 samples/generate_samples.py
卷场景：s1 根快照（第一轮评审），s2/s3 为第二轮分支，
s4/s5 为第三、四轮，覆盖 0..5 六个逻辑块。
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"


def write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")


def ov(lba: int, value: str, size: int = 4096) -> dict:
    return {"lba": lba, "value": value, "size": size}


def build_volume() -> dict:
    return {
        "volume_id": "vol-research-review",
        "default_block_size": 4096,
        "snapshots": [
            {"sid": "s1", "parent": None, "logical_time": 1,
             "overwrites": [
                 ov(0, "s1:申报书-A"),
                 ov(1, "s1:申报书-B"),
                 ov(2, "s1:预算表", 2048),
                 ov(3, "s1:评审意见占位"),
             ]},
            {"sid": "s2", "parent": "s1", "logical_time": 2,
             "overwrites": [
                 ov(2, "s2:预算表修订", 3072),
                 ov(4, "s2:第二轮评审意见"),
             ]},
            {"sid": "s3", "parent": "s1", "logical_time": 3,
             "overwrites": [
                 ov(3, "s3:第一轮评审意见"),
                 ov(5, "s3:结题草稿", 2048),
             ]},
            {"sid": "s4", "parent": "s2", "logical_time": 4,
             "overwrites": [
                 ov(0, "s4:申报书-A第三轮"),
                 ov(4, "s4:第三轮评审意见"),
             ]},
            {"sid": "s5", "parent": "s4", "logical_time": 5,
             "overwrites": [
                 ov(0, "s5:申报书-A第四轮"),
                 ov(4, "s5:第四轮评审意见", 3072),
                 ov(5, "s5:结题材料终稿"),
             ]},
        ],
    }


def main() -> None:
    write_json(DATA / "volume.json", build_volume())

    # ---------------- phase1：读者登记 + 读取（含异常视图）+ 阻断型删除 ----------------
    write_json(DATA / "phase1" / "readers.json", [
        {"reader_id": "rd-audit-1", "action": "register", "view": "s3"},
    ])
    write_json(DATA / "phase1" / "requests.json", [
        {"request_id": "r1", "view": "s1", "start_lba": 0, "end_lba": 5},
        {"request_id": "r2", "view": "s3", "start_lba": 0, "end_lba": 6},
        {"request_id": "r3", "view": "s5", "start_lba": 3, "end_lba": 6},
        {"request_id": "r4", "view": "s4", "start_lba": 0, "end_lba": 3},
        {"request_id": "r5", "view": "s99", "start_lba": 0, "end_lba": 1},
    ])
    write_json(DATA / "phase1" / "deletes.json", [
        {"order_id": "d1", "sid": "s3"},   # 活动读者阻断
        {"order_id": "d2", "sid": "s1"},   # 存活子快照阻断
        {"order_id": "d3", "sid": "s99"},  # 快照不存在
    ])

    # ---------------- phase2：释放读者，删除叶子 s5/s4（含重复删除） ----------------
    write_json(DATA / "phase2" / "readers.json", [
        {"reader_id": "rd-audit-1", "action": "release", "view": "s3"},
    ])
    write_json(DATA / "phase2" / "requests.json", [
        {"request_id": "r6", "view": "s5", "start_lba": 0, "end_lba": 6},
        {"request_id": "r7", "view": "s2", "start_lba": 2, "end_lba": 5},
    ])
    write_json(DATA / "phase2" / "deletes.json", [
        {"order_id": "d4", "sid": "s5"},
        {"order_id": "d5", "sid": "s5"},  # 重复删除
        {"order_id": "d6", "sid": "s2"},  # s5 已删但 s4 仍存活：子快照阻断
    ])

    # ---------------- phase3：s4 可删；删除视图读取触发 E_BLOCK_RECLAIMED ----------------
    write_json(DATA / "phase3" / "requests.json", [
        {"request_id": "r8", "view": "s5", "start_lba": 0, "end_lba": 6},
    ])
    write_json(DATA / "phase3" / "deletes.json", [
        {"order_id": "d7", "sid": "s4"},  # s5 已删，s4 成为叶子，允许删除
    ])

    # ---------------- phase4：依赖顺序裁决（输入父在前，仍须子先删） ----------------
    write_json(DATA / "phase4" / "requests.json", [
        {"request_id": "r9", "view": "s4", "start_lba": 0, "end_lba": 5},
        {"request_id": "r10", "view": "s3", "start_lba": 0, "end_lba": 6},
    ])
    write_json(DATA / "phase4" / "deletes.json", [
        {"order_id": "d8", "sid": "s1"},  # 输入顺序故意父在前
        {"order_id": "d9", "sid": "s3"},
        {"order_id": "d10", "sid": "s2"},
    ])

    # ---------------- 三份非法卷 ----------------
    write_json(DATA / "invalid" / "dup_snapshot.json", {
        "volume_id": "vol-dup",
        "snapshots": [
            {"sid": "s1", "parent": None, "logical_time": 1,
             "overwrites": [ov(0, "a")]},
            {"sid": "s1", "parent": None, "logical_time": 2,
             "overwrites": [ov(0, "b")]},
        ],
    })
    write_json(DATA / "invalid" / "missing_parent.json", {
        "volume_id": "vol-missing-parent",
        "snapshots": [
            {"sid": "s1", "parent": None, "logical_time": 1,
             "overwrites": [ov(0, "a")]},
            {"sid": "s2", "parent": "sX", "logical_time": 2,
             "overwrites": [ov(1, "b")]},
        ],
    })
    write_json(DATA / "invalid" / "cycle.json", {
        "volume_id": "vol-cycle",
        "snapshots": [
            {"sid": "s0", "parent": None, "logical_time": 0,
             "overwrites": [ov(9, "root")]},
            {"sid": "s1", "parent": "s2", "logical_time": 1,
             "overwrites": [ov(0, "a")]},
            {"sid": "s2", "parent": "s1", "logical_time": 2,
             "overwrites": [ov(1, "b")]},
        ],
    })
    print(f"样本已生成于 {DATA}")


if __name__ == "__main__":
    main()
