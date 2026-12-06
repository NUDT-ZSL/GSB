"""检查日记：逐步骤登记，带哈希链，输出 JSONL 与可读 Markdown。"""

from __future__ import annotations

from typing import Any

from .canonical import canonical_json, sha256_text, write_jsonl

GENESIS_HASH = sha256_text("parts-import-check-diary-genesis")


class Diary:
    def __init__(self) -> None:
        self.entries: list[dict[str, Any]] = []
        self._entry_seq = 0
        self._prev_hash = GENESIS_HASH

    def add(self, entry: dict[str, Any]) -> dict[str, Any]:
        self._entry_seq += 1
        record = dict(entry)
        record["diary_seq"] = self._entry_seq
        record["prev_hash"] = self._prev_hash
        unsigned = {key: value for key, value in record.items() if key != "entry_hash"}
        record["entry_hash"] = sha256_text(canonical_json(unsigned))
        self._prev_hash = record["entry_hash"]
        self.entries.append(record)
        return record

    def write_jsonl(self, path: str) -> None:
        write_jsonl(path, self.entries)

    def entries_for_batch(self, batch_id: str) -> list[dict[str, Any]]:
        return [entry for entry in self.entries if entry.get("batch_id") == batch_id]

    def verify_chain(self) -> bool:
        prev = GENESIS_HASH
        for entry in self.entries:
            if entry.get("prev_hash") != prev:
                return False
            unsigned = {key: value for key, value in entry.items() if key != "entry_hash"}
            if sha256_text(canonical_json(unsigned)) != entry.get("entry_hash"):
                return False
            prev = entry["entry_hash"]
        return True


def render_diary_markdown(entries: list[dict[str, Any]], title: str = "导入检查日记") -> str:
    lines = [f"# {title}", "", f"共 {len(entries)} 条记录（哈希链可校验，重跑同种子逐字段一致）。", ""]
    for entry in entries:
        kind = entry.get("kind", "step")
        seq = entry.get("stmt_seq")
        batch = entry.get("batch_id", "-")
        header = f"## #{entry['diary_seq']} `{kind}`"
        meta = [f"批次 `{batch}`"]
        if seq is not None:
            meta.append(f"语句序号 `{seq}`")
        if entry.get("event_id"):
            meta.append(f"事件 `{entry['event_id']}`")
        if entry.get("event_type"):
            meta.append(f"类型 `{entry['event_type']}`")
        lines.append(header + "（" + "，".join(meta) + "）")
        lines.append("")
        if entry.get("title"):
            lines.append(f"- 说明：{entry['title']}")
        if entry.get("status"):
            lines.append(f"- 处理状态：**{entry['status']}**")
        if entry.get("pending_checks"):
            lines.append("- 待校验键集合：")
            for check in entry["pending_checks"]:
                keys_text = "; ".join(
                    f"{item.get('column')}={item.get('value')!r}" for item in check.get("keys", [])
                )
                lines.append(
                    f"  - `{check.get('constraint')}` [{check.get('timing')}] "
                    f"`{check.get('field_path')}`：{keys_text or '（无键）'}"
                )
        if entry.get("immediate_checks"):
            lines.append("- 立即检查结论：")
            for check in entry["immediate_checks"]:
                verdict = "通过" if check.get("ok") else "违规"
                lines.append(f"  - {verdict}：`{check.get('constraint')}` `{check.get('field_path')}` {check.get('detail', '')}")
        if entry.get("error"):
            lines.append(f"- 报错/中止原因：{entry['error']}")
        if entry.get("validation_summary"):
            summary = entry["validation_summary"]
            lines.append(
                "- 统一校验结论："
                f"孤儿 {summary.get('orphan_count', 0)}，"
                f"循环组 {summary.get('cycle_group_count', 0)}（硬冲突 {summary.get('conflict_cycle_group_count', 0)}），"
                f"唯一冲突 {summary.get('unique_conflict_count', 0)}，"
                f"立即拒绝事件 {summary.get('immediate_rejection_count', 0)}。"
            )
        if entry.get("verdict"):
            lines.append(f"- 裁决：**{entry['verdict']}**")
            for reason in entry.get("reasons", []):
                lines.append(f"  - 依据 `{reason.get('code')}`：{reason.get('message')}")
            if entry.get("rollback_families"):
                lines.append(f"- 回滚部件族：{', '.join(f'`{f}`' for f in entry['rollback_families'])}")
            if entry.get("affected_record_ids"):
                ids = ", ".join(
                    f"`{item['table']}:{item['record_id']}`" for item in entry["affected_record_ids"][:20]
                )
                more = f" …（共 {len(entry['affected_record_ids'])} 条）" if len(entry["affected_record_ids"]) > 20 else ""
                lines.append(f"- 受影响记录：{ids}{more}")
        if entry.get("sql_actions"):
            lines.append("- 执行语句：")
            for action in entry["sql_actions"]:
                lines.append(f"  - `{action.get('sql')}` 参数={action.get('params')!r}")
        if entry.get("version") is not None and kind in ("commit", "batch_commit"):
            lines.append(f"- 提交版本号：`v{entry['version']}`，快照哈希 `{entry.get('snapshot_hash', '')[:16]}…`")
        if entry.get("state_match_pre_txn") is not None:
            lines.append(f"- 回滚后状态与事务前快照一致：**{entry['state_match_pre_txn']}**")
        lines.append(f"- 条目哈希：`{entry['entry_hash'][:24]}…`")
        lines.append("")
    return "\n".join(lines)
