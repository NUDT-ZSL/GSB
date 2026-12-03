"""确定性文件读写工具。

numpy 自带的 .npz 基于 ZIP 容器，内嵌写入时间戳，无法保证逐字节一致。
这里自定义仅由数组内容与名称构成的 .npk 容器（底层复用 npy 编码），
配合键排序的 JSON 元数据，保证同参数重复产出逐字节相同。
"""

import io
import json
import os
import struct

import numpy as np

MAGIC = b"NPK1"


def _write_npy(handle, array):
    np.lib.format.write_array(handle, np.ascontiguousarray(array), allow_pickle=False)


def _read_npy(handle):
    return np.lib.format.read_array(handle, allow_pickle=False)


def write_bundle(path, arrays, meta):
    """写入数组包与同名 .json 元数据，输出内容确定性可复现。"""
    handle = io.BytesIO()
    handle.write(MAGIC)
    handle.write(struct.pack("<I", len(arrays)))
    for name in sorted(arrays):
        encoded = name.encode("utf-8")
        handle.write(struct.pack("<H", len(encoded)))
        handle.write(encoded)
        _write_npy(handle, arrays[name])
    with open(path, "wb") as target:
        target.write(handle.getvalue())
    write_json(path + ".json", meta)


def read_bundle(path):
    """读取 write_bundle 产出的数组包与元数据。"""
    with open(path, "rb") as source:
        magic = source.read(4)
        if magic != MAGIC:
            raise ValueError(f"非法数据包: {path}")
        (count,) = struct.unpack("<I", source.read(4))
        arrays = {}
        for _ in range(count):
            (name_len,) = struct.unpack("<H", source.read(2))
            name = source.read(name_len).decode("utf-8")
            arrays[name] = _read_npy(source)
    with open(path + ".json", "r", encoding="utf-8") as source:
        meta = json.load(source)
    return arrays, meta


def dumps_json(payload):
    """键排序、固定分隔符的确定性 JSON 文本。"""
    return json.dumps(
        _to_jsonable(payload),
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )


def write_json(path, payload):
    with open(path, "w", encoding="utf-8") as target:
        target.write(dumps_json(payload))
        target.write("\n")


def _to_jsonable(value):
    if isinstance(value, dict):
        return {str(key): _to_jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_to_jsonable(item) for item in value]
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, np.ndarray):
        return value.tolist()
    return value


def ensure_dir(path):
    os.makedirs(path, exist_ok=True)
    return path
