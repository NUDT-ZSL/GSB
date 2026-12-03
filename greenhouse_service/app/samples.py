"""确定性查询事件序列：多指标汇总 SQL 与取消请求到达的整数逻辑时刻。"""

import json
from pathlib import Path

from . import planner
from .dataset import SEED

SAMPLE_SQL = {
    "STMT-101": (
        "SELECT block_id, variety, AVG(yield_kg) AS avg_yield, "
        "AVG(moisture_pct) AS avg_moisture "
        "FROM trial_records "
        "WHERE moisture_pct >= 12 "
        "GROUP BY block_id, variety "
        "ORDER BY block_id, avg_yield DESC"
    ),
    "STMT-102": (
        "SELECT block_id, variety, AVG(yield_kg) AS avg_yield, "
        "AVG(moisture_pct) AS avg_moisture, "
        "RANK() OVER (PARTITION BY block_id ORDER BY AVG(yield_kg) DESC) AS yield_rank "
        "FROM trial_records "
        "WHERE moisture_pct >= 12 "
        "GROUP BY block_id, variety "
        "ORDER BY block_id, yield_rank"
    ),
    "STMT-103": (
        "SELECT block_id, variety, AVG(yield_kg) AS avg_yield, "
        "AVG(moisture_pct) AS avg_moisture "
        "FROM trial_records "
        "WHERE yield_kg >= 20 "
        "GROUP BY block_id, variety "
        "ORDER BY block_id, variety"
    ),
}


def generate_events(db_path, samples_dir: Path):
    """依据真实计划长度选取取消逻辑时刻，覆盖三类裁决分支。"""
    events = []
    seq = 0
    for sid, sql in SAMPLE_SQL.items():
        plan = planner.build_plan(db_path, sid, sql)
        checkpoints = plan["checkpoints"]
        total = len(checkpoints)
        if sid == "STMT-101":
            cancel_at = 2
        elif sid == "STMT-102":
            window_cp = next(
                c for c in checkpoints if c["segment_type"] == "window_finalize"
            )
            cancel_at = window_cp["end_time"] - 1
        else:
            cancel_at = total + 5
        seq += 1
        events.append({"seq": seq, "type": "submit", "statement_id": sid, "sql": sql})
        seq += 1
        events.append(
            {
                "seq": seq,
                "type": "cancel",
                "statement_id": sid,
                "logical_time": cancel_at,
            }
        )

    payload = {"seed": SEED, "events": events}
    samples_dir.mkdir(parents=True, exist_ok=True)
    (samples_dir / "query_events.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return payload
