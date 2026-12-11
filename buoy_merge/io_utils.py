"""Small JSON / safetensors helpers.

``safetensors`` is a declared dependency of the platform image.  The fallback
writer keeps the workbench usable in stripped-down local images as well; it
emits the exact safetensors container layout (8-byte little-endian header size,
JSON header, packed tensor bytes).
"""

from __future__ import annotations

import json
import os
import struct
from pathlib import Path
from typing import Dict, Mapping

import numpy as np


def read_json(path: os.PathLike | str) -> dict:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def write_json(path: os.PathLike | str, obj: Mapping | list) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")


def _save_safetensors_fallback(path: Path, tensors: Mapping[str, np.ndarray]) -> None:
    header: dict = {"__metadata__": {"format": "pt"}}
    offset = 0
    payloads: list[bytes] = []
    for name in sorted(tensors):
        array = np.ascontiguousarray(tensors[name])
        if array.dtype == np.float64:
            array = array.astype(np.float32)
        if array.dtype not in (np.float16, np.float32, np.int64, np.int32, np.uint8, np.int8):
            array = array.astype(np.float32)
        raw = array.tobytes(order="C")
        safetensor_dtypes = {
            np.dtype(np.float16): "F16",
            np.dtype(np.float32): "F32",
            np.dtype(np.float64): "F64",
            np.dtype(np.int64): "I64",
            np.dtype(np.int32): "I32",
            np.dtype(np.uint8): "U8",
            np.dtype(np.int8): "I8",
        }
        header[name] = {
            "dtype": safetensor_dtypes[array.dtype],
            "shape": list(array.shape),
            "data_offsets": [offset, offset + len(raw)],
        }
        offset += len(raw)
        payloads.append(raw)
    encoded = json.dumps(header, separators=(",", ":")).encode("utf-8")
    encoded += b" " * ((8 - len(encoded) % 8) % 8)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(struct.pack("<Q", len(encoded)))
        fh.write(encoded)
        for raw in payloads:
            fh.write(raw)


def _load_safetensors_fallback(path: Path) -> Dict[str, np.ndarray]:
    dtype_map = {
        "F16": np.float16,
        "F32": np.float32,
        "F64": np.float64,
        "I64": np.int64,
        "I32": np.int32,
        "U8": np.uint8,
        "I8": np.int8,
    }
    with open(path, "rb") as fh:
        length = struct.unpack("<Q", fh.read(8))[0]
        header = json.loads(fh.read(length).decode("utf-8"))
        body = fh.read()
    out: Dict[str, np.ndarray] = {}
    for name, info in header.items():
        if name == "__metadata__":
            continue
        start, end = info["data_offsets"]
        dtype = dtype_map[info["dtype"]]
        out[name] = np.frombuffer(body[start:end], dtype=dtype).reshape(info["shape"]).copy()
    return out


def save_tensors(path: os.PathLike | str, tensors: Mapping[str, np.ndarray]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        from safetensors.numpy import save_file  # type: ignore

        save_file({k: np.ascontiguousarray(v) for k, v in tensors.items()}, str(path))
    except Exception:
        _save_safetensors_fallback(path, tensors)


def load_tensors(path: os.PathLike | str) -> Dict[str, np.ndarray]:
    path = Path(path)
    try:
        from safetensors.numpy import load_file  # type: ignore

        return dict(load_file(str(path)))
    except Exception:
        return _load_safetensors_fallback(path)

