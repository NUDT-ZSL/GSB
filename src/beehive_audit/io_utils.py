"""WAV 读写与确定性结果落盘工具（仅标准库 + NumPy）。"""
from __future__ import annotations

import csv
import hashlib
import json
import shutil
import wave
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np


def read_wav(path: str | Path) -> tuple[int, np.ndarray]:
    """读取单声道/多声道 16/32-bit PCM WAV，返回 (采样率, float64 单声道[-1,1])。"""
    path = Path(path)
    with wave.open(str(path), "rb") as wf:
        sr = wf.getframerate()
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        frames = wf.readframes(wf.getnframes())
    if sampwidth == 2:
        data = np.frombuffer(frames, dtype="<i2").astype(np.float64) / 32768.0
    elif sampwidth == 4:
        data = np.frombuffer(frames, dtype="<i4").astype(np.float64) / 2147483648.0
    elif sampwidth == 1:
        data = (np.frombuffer(frames, dtype=np.uint8).astype(np.float64) - 128.0) / 128.0
    else:
        raise ValueError(f"不支持的 WAV 位深: {sampwidth} bytes @ {path}")
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1)
    return sr, data


def write_wav(path: str | Path, sample_rate: int, signal: np.ndarray) -> None:
    """把 float 波形裁剪到 [-1,1] 后写成 16-bit PCM 单声道 WAV。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    clipped = np.clip(np.asarray(signal, dtype=np.float64), -1.0, 1.0)
    pcm = np.rint(clipped * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())


def write_json(path: str | Path, obj: Any) -> None:
    """确定性 JSON：固定缩进、排序键、统一换行、末尾换行。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)
    path.write_text(text + "\n", encoding="utf-8")


def read_json(path: str | Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_csv(
    path: str | Path,
    rows: Sequence[dict[str, Any]],
    fieldnames: Sequence[str],
) -> None:
    """按固定列顺序写 CSV；None 写为空串；浮点由 Python 最短 repr 保证跨运行一致。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(fieldnames), lineterminator="\n",
                                extrasaction="raise")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: ("" if row.get(key) is None else row.get(key, ""))
                             for key in fieldnames})


def read_csv(path: str | Path) -> list[dict[str, str]]:
    with Path(path).open("r", encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def clear_dir(path: str | Path) -> Path:
    """运行前清空输出目录，避免上一轮旧清单混入（任务明确要求）。"""
    path = Path(path)
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True, exist_ok=True)
    return path


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def iter_files(root: str | Path) -> Iterable[Path]:
    root = Path(root)
    if not root.exists():
        return
    for path in sorted(root.rglob("*")):
        if path.is_file():
            yield path


def directory_fingerprint(root: str | Path) -> dict[str, str]:
    """相对路径 -> sha256，用于重复运行逐字段/逐字节一致性比对。"""
    root = Path(root)
    return {str(p.relative_to(root)): sha256_file(p) for p in iter_files(root)}
