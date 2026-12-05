"""归因结果的本地持久化与按训练批次回查。"""

import json
from pathlib import Path
from typing import Any

INDEX_FILE = "index.json"
REPORT_SUFFIX = ".report.json"


def _canonical(payload: Any) -> str:
    """规范化 JSON 文本：排序键、无多余空白，保证逐字节稳定。"""
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


class ReportStore:
    """runs/history 目录上的轻量持久化仓库。"""

    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.history_dir = self.root / "history"
        self.index_path = self.history_dir / INDEX_FILE
        self.history_dir.mkdir(parents=True, exist_ok=True)
        if not self.index_path.exists():
            self._write_index({"batches": []})

    def _write_index(self, payload: dict) -> None:
        self.index_path.write_text(
            _canonical(payload) + "\n", encoding="utf-8"
        )

    def _read_index(self) -> dict:
        return json.loads(self.index_path.read_text(encoding="utf-8"))

    def save(self, report: dict) -> Path:
        """保存报告并登记批次索引；同批次重跑覆盖同一文件。"""
        batch_id = report["batch_id"]
        filename = f"{batch_id}{REPORT_SUFFIX}"
        report_path = self.history_dir / filename
        report_path.write_text(_canonical(report) + "\n", encoding="utf-8")

        index = self._read_index()
        entries = [
            entry
            for entry in index["batches"]
            if entry["batch_id"] != batch_id
        ]
        entries.append(
            {
                "batch_id": batch_id,
                "report_file": filename,
                "group_count": report["summary"]["group_count"],
                "device_count": report["summary"]["device_count"],
                "step_count": report["summary"]["step_count"],
                "bottleneck_count": report["summary"]["bottleneck_count"],
                "contradiction_count": report["summary"][
                    "contradiction_count"
                ],
            }
        )
        entries.sort(key=lambda entry: entry["batch_id"])
        self._write_index({"batches": entries})
        return report_path

    def load(self, batch_id: str) -> dict:
        path = self.history_dir / f"{batch_id}{REPORT_SUFFIX}"
        if not path.exists():
            raise KeyError(f"未找到批次 {batch_id} 的历史归因结果：{path}")
        return json.loads(path.read_text(encoding="utf-8"))

    def list_batches(self) -> list[dict]:
        return list(self._read_index()["batches"])

    def exists(self, batch_id: str) -> bool:
        return (self.history_dir / f"{batch_id}{REPORT_SUFFIX}").exists()


def normalize_report(report: dict) -> Any:
    """把报告规整为可比较的规范对象（已截断浮点不做二次处理）。"""
    return json.loads(_canonical(report))
