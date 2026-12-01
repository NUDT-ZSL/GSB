"""固定种子的确定性样本生成器：交接事件流、断网区间与重传批次声明。

产出样本文件（JSON）：
- events.json          交接事件流（含整批重传、部分重发、序号冲突、未声明事件、缺字段事件）
- batches.json         终端批次声明（含缺字段、重复声明、范围倒置三类非法声明）
- offline_windows.json 各终端断网区间（信息性数据，随报告输出）
- append_events.json   追加事件流（用于增量同步）
- append_batches.json  追加/变更的批次声明（含批次 5 的声明范围变更）
"""
import json
import random
from datetime import datetime, timedelta
from pathlib import Path

SEED = 20261201
SITES = ["S1", "S2", "S3"]
MATERIALS = ["M01", "M02", "M03", "M04"]
BASE_TIME = datetime(2026, 11, 30, 8, 0, 0)
APPEND_TIME = datetime(2026, 12, 1, 8, 0, 0)


def _event_factory(rng, base_time):
    clock = [0]

    def ev(terminal, batch_id, seq):
        clock[0] += 7
        return {
            "terminal_id": terminal,
            "event_seq": seq,
            "site": rng.choice(SITES),
            "material": rng.choice(MATERIALS),
            "quantity": rng.randint(1, 50),
            "local_time": (base_time + timedelta(minutes=clock[0])).isoformat(),
            "batch_id": batch_id,
        }

    return ev


def _clone(src, batch_id):
    return dict(src, batch_id=batch_id)


def build_base_events(rng):
    ev = _event_factory(rng, BASE_TIME)
    b1 = [ev("T1", 1, s) for s in range(1, 11)]
    b2 = [ev("T1", 2, s) for s in range(11, 21)]
    b3 = [ev("T2", 3, s) for s in range(1, 9)]
    # 批次 4：批次 1 的整批重传（事件内容完全一致）
    b4 = [_clone(e, 4) for e in b1]
    # 批次 5：声明范围 15..25，其中 15..20 与批次 2 重叠（部分重发），21..25 为新事件
    b5 = [_clone(e, 5) for e in b2 if e["event_seq"] >= 15]
    b5 += [ev("T1", 5, s) for s in range(21, 26)]
    dup22 = _clone(b5[7], 5)                                   # 同批次内重发 seq=22
    conflict23 = dict(_clone(b5[8], 5),
                      quantity=b5[8]["quantity"] + 100)        # 同一去重键不同数量：序号冲突
    b5 += [dup22, conflict23]
    b6 = [ev("T2", 6, s) for s in range(9, 13)]
    undeclared13 = ev("T2", 6, 13)                             # 超出批次 6 声明范围 9..12
    b7 = [ev("T2", 7, s) for s in (13, 14)]                    # 所属批次声明缺字段，将被拒绝
    b9 = [ev("T2", 9, 15)]                                     # 所属批次声明范围倒置，将被拒绝
    malformed = {"terminal_id": "T2", "event_seq": 12, "site": "S1", "quantity": 5,
                 "local_time": BASE_TIME.isoformat(), "batch_id": 6}   # 缺 material 字段
    return b1 + b2 + b3 + b4 + b5 + b6 + [undeclared13] + b7 + b9 + [malformed]


def build_base_declarations():
    return [
        {"batch_id": 1, "terminal_id": "T1", "seq_start": 1, "seq_end": 10},
        {"batch_id": 2, "terminal_id": "T1", "seq_start": 11, "seq_end": 20},
        {"batch_id": 3, "terminal_id": "T2", "seq_start": 1, "seq_end": 8},
        {"batch_id": 4, "terminal_id": "T1", "seq_start": 1, "seq_end": 10},
        {"batch_id": 5, "terminal_id": "T1", "seq_start": 15, "seq_end": 25},
        {"batch_id": 6, "terminal_id": "T2", "seq_start": 9, "seq_end": 12},
        {"batch_id": 7, "terminal_id": "T2", "seq_start": 13},                 # 缺 seq_end
        {"batch_id": 5, "terminal_id": "T1", "seq_start": 15, "seq_end": 25},  # 重复声明
        {"batch_id": 9, "terminal_id": "T2", "seq_start": 20, "seq_end": 10},  # 范围倒置
    ]


def build_offline_windows():
    return {
        "T1": [{"start": "2026-11-30T08:00:00", "end": "2026-11-30T14:00:00"}],
        "T2": [{"start": "2026-11-30T09:00:00", "end": "2026-11-30T16:00:00"}],
    }


def build_append(rng):
    ev = _event_factory(rng, APPEND_TIME)
    events = [ev("T2", 10, s) for s in range(13, 21)]   # 新批次 10
    events += [ev("T1", 5, s) for s in (26, 27)]        # 批次 5 范围变更后新增事件
    declarations = [
        {"batch_id": 10, "terminal_id": "T2", "seq_start": 13, "seq_end": 20},
        {"batch_id": 5, "terminal_id": "T1", "seq_start": 15, "seq_end": 27},  # 声明范围变更
    ]
    return events, declarations


def generate(out_dir):
    rng = random.Random(SEED)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    events = build_base_events(rng)
    append_events, append_decls = build_append(rng)
    files = {
        "events.json": events,
        "batches.json": build_base_declarations(),
        "offline_windows.json": build_offline_windows(),
        "append_events.json": append_events,
        "append_batches.json": append_decls,
    }
    for name, payload in files.items():
        (out / name).write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                                encoding="utf-8")
    return sorted(files)


if __name__ == "__main__":
    import sys

    target = sys.argv[1] if len(sys.argv) > 1 else "samples"
    for name in generate(target):
        print(f"已生成 {target}/{name}")
