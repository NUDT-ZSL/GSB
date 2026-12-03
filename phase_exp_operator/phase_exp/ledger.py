"""误差账本：追加运行记录与逐边配置/误差索引，支持按边编号回查。

账本文件:
    ledger.jsonl       每次运行/基准的配置、误差分布与推荐配置（一行一条）
    edge_ledger.jsonl 每条边在每个配置组合下的块号与误差值（一行一条）

query-edge 子命令直接流式扫描 edge_ledger.jsonl，
可按 edge_id（可选 combo/run 过滤）回查该边所用查表位数、块大小与误差。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

LEDGER_FILE = "ledger.jsonl"
EDGE_LEDGER_FILE = "edge_ledger.jsonl"


class ErrorLedger:
    def __init__(self, output_dir: str | Path):
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.ledger_path = self.output_dir / LEDGER_FILE
        self.edge_ledger_path = self.output_dir / EDGE_LEDGER_FILE

    def append_run_record(self, record: dict[str, Any]) -> None:
        with self.ledger_path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")

    def append_edge_records(self, records: Iterable[dict[str, Any]]) -> int:
        count = 0
        with self.edge_ledger_path.open("a", encoding="utf-8", newline="\n") as fh:
            for record in records:
                fh.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
                count += 1
        return count

    def list_runs(self) -> list[dict[str, Any]]:
        if not self.ledger_path.exists():
            return []
        runs: list[dict[str, Any]] = []
        with self.ledger_path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    runs.append(json.loads(line))
        return runs

    def query_edge(
        self,
        edge_id: str,
        run_id: str | None = None,
        combo_id: str | None = None,
        latest_only: bool = False,
    ) -> list[dict[str, Any]]:
        """按边编号回查；返回匹配的逐边账本记录（按写入顺序）。"""
        if not self.edge_ledger_path.exists():
            return []
        matches: list[dict[str, Any]] = []
        with self.edge_ledger_path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                record = json.loads(line)
                if record.get("edge_id") != edge_id:
                    continue
                if run_id is not None and record.get("run_id") != run_id:
                    continue
                if combo_id is not None and record.get("combo_id") != combo_id:
                    continue
                matches.append(record)
        if latest_only and matches:
            last_run = matches[-1].get("run_id")
            matches = [m for m in matches if m.get("run_id") == last_run]
        return matches

    def query_edge_summary(self, edge_id: str) -> dict[str, Any]:
        """汇总某条边在账本中的全部配置-误差记录。"""
        records = self.query_edge(edge_id)
        return {"edge_id": edge_id, "record_count": len(records), "records": records}
