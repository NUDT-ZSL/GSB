"""确定性 JSON 读写与输入指纹工具。"""

import hashlib
import json
import os


def write_json(path, obj):
    """以固定缩进与换行写出 JSON，保证同内容逐字节一致。"""
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    payload = json.dumps(obj, ensure_ascii=False, indent=2)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(payload)
        handle.write("\n")


def read_json(path):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def fingerprint_files(paths):
    """对若干输入文件的原始字节计算 sha256 指纹，用于重启时核对输入是否变化。"""
    digest = hashlib.sha256()
    for path in paths:
        with open(path, "rb") as handle:
            digest.update(handle.read())
        digest.update(b"\x00")
    return digest.hexdigest()
