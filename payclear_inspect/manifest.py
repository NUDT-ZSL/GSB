"""备份批次的目录布局、清单结构与原子 JSON 读写。"""

import json
import os
import tempfile

SCHEMA_VERSION = 1
DEFAULT_BLOCK_SIZE = 4096

# 文件三种巡检状态
STATUS_OK = "ok"                    # 完好
STATUS_CORRUPTED = "corrupted"      # 损坏（长度一致但块级校验不一致）
STATUS_LENGTH_MISMATCH = "length_mismatch"  # 长度不符

# 修复后三种最终结果
OUTCOME_FULLY_RECOVERED = "fully_recovered"  # 完全恢复
OUTCOME_PARTIALLY_RECOVERED = "partially_recovered"  # 部分恢复
OUTCOME_FAILED = "repair_failed"             # 修复失败

METHOD_ERASURE = "stripe_erasure"     # 条带纠删重建
METHOD_MIRROR = "mirror_fallback"     # 镜像副本回退


def batch_dir(root, batch_id):
    return os.path.join(root, batch_id)


def backup_dir(root, batch_id):
    return os.path.join(batch_dir(root, batch_id), "backup")


def records_dir(root, batch_id):
    return os.path.join(batch_dir(root, batch_id), "records")


def report_dir(root, batch_id):
    return os.path.join(batch_dir(root, batch_id), "reports")


def data_path(root, batch_id, file_name):
    return os.path.join(backup_dir(root, batch_id), file_name)


def parity_pack_path(root, batch_id, file_name):
    return os.path.join(
        backup_dir(root, batch_id), "_redundancy", file_name + ".parity"
    )


def mirror_pack_path(root, batch_id, file_name):
    return os.path.join(
        backup_dir(root, batch_id), "_redundancy", file_name + ".mirror"
    )


def manifest_path(root, batch_id):
    return os.path.join(backup_dir(root, batch_id), "manifest.json")


def corruption_plan_path(root, batch_id):
    return os.path.join(backup_dir(root, batch_id), "corruption_plan.json")


def file_record_path(root, batch_id, file_name):
    return os.path.join(records_dir(root, batch_id), file_name + ".json")


def report_json_path(root, batch_id):
    return os.path.join(report_dir(root, batch_id), "audit_report.json")


def report_text_path(root, batch_id):
    return os.path.join(report_dir(root, batch_id), "audit_report.txt")


def block_offset(block_index, block_size):
    """块编号 -> 文件字节偏移，换算口径与生成器声明的块大小严格一致。"""
    return block_index * block_size


def stripe_of_block(block_index, k):
    """数据块编号 -> 所属条带编号。"""
    return block_index // k


def ensure_dir(path):
    os.makedirs(path, exist_ok=True)


def dump_json(obj, path):
    """以稳定键序、固定缩进原子写入 JSON，避免中断产生半截文件。"""
    ensure_dir(os.path.dirname(path))
    descriptor, tmp_path = tempfile.mkstemp(
        prefix=".tmp-", suffix=".json", dir=os.path.dirname(path)
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(obj, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise


def load_json(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)
