"""巡检/修复记录的批次持久化与断点续跑。

每个文件处理完成后，把“巡检结论 + 修复记录”作为一个整体原子写入
``records/<file>.json``（先写临时文件再 ``os.replace``）。因此：
- 中断时只有“已原子落盘的完整文件记录”和“尚未开始的文件”两种状态，
  不会出现写了一半的结论；
- 重新运行时跳过已有完整记录的文件，从下一个未完成文件继续；
- 全部文件的处理顺序由清单固定，续跑与一次性运行产出完全一致。
"""

import os

from . import inspector, manifest, repair


def completed_files(root, batch_id):
    """返回已原子落盘结论的文件名集合。"""
    directory = manifest.records_dir(root, batch_id)
    if not _exists(directory):
        return set()
    return {
        name[: -len(".json")]
        for name in _list_dir(directory)
        if name.endswith(".json")
    }


def run_batch(manifest_doc, root, batch_id, max_files=None, crash_after=None):
    """逐文件执行“巡检 -> 修复 -> 复检 -> 落盘”，支持断点续跑。

    Args:
        max_files: 本次最多处理多少个（之前未完成的）文件，用于演示中断。
        crash_after: 测试钩子：处理完指定数量文件后抛出 ``RuntimeError``，
            模拟进程在落盘之后被杀死。

    Returns:
        ``(records, skipped, processed_names)``：本次新处理的记录列表、
        跳过的已完成文件名列表、本次处理的文件名列表。
    """
    done = completed_files(root, batch_id)
    records = []
    skipped = []
    processed_names = []
    processed_this_run = 0
    manifest.ensure_dir(manifest.records_dir(root, batch_id))

    for file_entry in manifest_doc["files"]:
        file_name = file_entry["file_name"]
        if file_name in done:
            skipped.append(file_name)
            continue
        if max_files is not None and processed_this_run >= max_files:
            break

        inspection = inspector.inspect_file(file_entry, root, batch_id)
        repair_record = repair.repair_file(
            file_entry, inspection, root, batch_id
        )
        record = {
            "schema_version": manifest.SCHEMA_VERSION,
            "batch_id": batch_id,
            "file_name": file_name,
            "inspection": inspection,
            "repair": repair_record,
        }
        manifest.dump_json(
            record,
            manifest.file_record_path(root, batch_id, file_name),
        )
        records.append(record)
        processed_names.append(file_name)
        processed_this_run += 1

        if crash_after is not None and processed_this_run >= crash_after:
            raise RuntimeError(
                "模拟进程中断：已落盘 %d 个文件结论" % processed_this_run
            )

    return records, skipped, processed_names


def load_all_records(root, batch_id):
    """按清单顺序加载全部已落盘文件记录。"""
    manifest_doc = manifest.load_json(manifest.manifest_path(root, batch_id))
    records = []
    for entry in manifest_doc["files"]:
        path = manifest.file_record_path(root, batch_id, entry["file_name"])
        if _exists(path):
            records.append(manifest.load_json(path))
    return manifest_doc, records

def _exists(path):
    return os.path.exists(path)


def _list_dir(path):
    return os.listdir(path)
