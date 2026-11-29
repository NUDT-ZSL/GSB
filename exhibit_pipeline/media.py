from __future__ import annotations

import json
import math
import subprocess
import wave
from pathlib import Path
from typing import Any, Iterator

import numpy as np

from .util import ensure_dir


def write_npz_frames(
    path: str | Path,
    frames: np.ndarray,
    *,
    frame_times_us: np.ndarray | None = None,
    metadata: dict[str, Any] | None = None,
) -> Path:
    target = Path(path)
    ensure_dir(target.parent)
    payload: dict[str, Any] = {"frames": frames.astype(np.uint8, copy=False)}
    if frame_times_us is not None:
        payload["frame_times_us"] = np.asarray(frame_times_us, dtype=np.int64)
    payload["metadata_json"] = np.asarray(json.dumps(metadata or {}, ensure_ascii=False))
    np.savez_compressed(target, **payload)
    return target


def read_npz_frames(path: str | Path) -> tuple[np.ndarray, np.ndarray | None, dict[str, Any]]:
    with np.load(Path(path), allow_pickle=False) as archive:
        frames = np.asarray(archive["frames"], dtype=np.uint8)
        frame_times = np.asarray(archive["frame_times_us"], dtype=np.int64) if "frame_times_us" in archive else None
        metadata = json.loads(str(archive["metadata_json"].item())) if "metadata_json" in archive else {}
    return frames, frame_times, metadata


def write_pcm16_wav(path: str | Path, samples: np.ndarray, sample_rate: int, channels: int) -> Path:
    target = Path(path)
    ensure_dir(target.parent)
    array = np.asarray(samples)
    if array.ndim == 1:
        array = array[:, None]
    if array.shape[1] != channels:
        raise ValueError(f"channel mismatch: got {array.shape[1]}, expected {channels}")
    pcm = float_to_pcm16(array)
    with wave.open(str(target), "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(pcm.tobytes())
    return target


def read_pcm16_wav(path: str | Path) -> tuple[np.ndarray, int, int]:
    with wave.open(str(path), "rb") as handle:
        channels = handle.getnchannels()
        rate = handle.getframerate()
        width = handle.getsampwidth()
        if width != 2:
            raise ValueError(f"expected 16-bit PCM, got {width * 8}-bit")
        raw = handle.readframes(handle.getnframes())
    pcm = np.frombuffer(raw, dtype="<i2")
    if pcm.size % channels:
        raise ValueError("truncated PCM payload")
    return pcm.reshape(-1, channels).astype(np.float32) / 32768.0, rate, channels


def float_to_pcm16(samples: np.ndarray) -> np.ndarray:
    clipped = np.clip(np.asarray(samples, dtype=np.float32), -1.0, 32767.0 / 32768.0)
    return np.round(clipped * 32768.0).astype("<i2")


def write_pcm16_raw(path: str | Path, samples: np.ndarray) -> Path:
    target = Path(path)
    ensure_dir(target.parent)
    target.write_bytes(float_to_pcm16(samples).tobytes())
    return target


def resize_rgb_bilinear(frames: np.ndarray, out_h: int, out_w: int) -> np.ndarray:
    """Resize N RGB uint8 frames with separable bilinear interpolation."""
    source = np.asarray(frames, dtype=np.float32)
    if source.ndim == 3:
        source = source[None, ...]
    n, src_h, src_w, channels = source.shape
    if channels != 3:
        raise ValueError("expected RGB frames")
    if src_h == out_h and src_w == out_w:
        return source.astype(np.uint8, copy=False)
    ys = (np.arange(out_h, dtype=np.float32) + 0.5) * (src_h / out_h) - 0.5
    xs = (np.arange(out_w, dtype=np.float32) + 0.5) * (src_w / out_w) - 0.5
    ys = np.clip(ys, 0.0, src_h - 1.0)
    xs = np.clip(xs, 0.0, src_w - 1.0)
    y0 = np.floor(ys).astype(np.int64)
    x0 = np.floor(xs).astype(np.int64)
    y1 = np.minimum(y0 + 1, src_h - 1)
    x1 = np.minimum(x0 + 1, src_w - 1)
    wy = (ys - y0)[None, :, None, None]
    wx = (xs - x0)[None, None, :, None]
    top = source[:, y0[:, None], x0[None, :], :] * (1.0 - wx) + source[:, y0[:, None], x1[None, :], :] * wx
    bottom = source[:, y1[:, None], x0[None, :], :] * (1.0 - wx) + source[:, y1[:, None], x1[None, :], :] * wx
    result = top * (1.0 - wy) + bottom * wy
    return np.clip(np.rint(result), 0, 255).astype(np.uint8)


def resize_frame_bilinear(frame: np.ndarray, out_h: int, out_w: int) -> np.ndarray:
    return resize_rgb_bilinear(frame[None, ...], out_h, out_w)[0]


def blend_frames(a: np.ndarray, b: np.ndarray, weight: float) -> np.ndarray:
    if weight <= 0.0:
        return np.asarray(a, dtype=np.uint8)
    if weight >= 1.0:
        return np.asarray(b, dtype=np.uint8)
    mixed = np.asarray(a, dtype=np.float32) * (1.0 - weight) + np.asarray(b, dtype=np.float32) * weight
    return np.clip(np.rint(mixed), 0, 255).astype(np.uint8)


def extract_rgb_frames(
    path: str | Path,
    width: int,
    height: int,
    *,
    stream: str = "v:0",
    max_frames: int | None = None,
) -> Iterator[np.ndarray]:
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-i",
        str(path),
        "-map",
        f"0:{stream}",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-",
    ]
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
        assert process.stdout is not None
        frame_bytes = width * height * 3
        count = 0
        while max_frames is None or count < max_frames:
            payload = process.stdout.read(frame_bytes)
            if len(payload) != frame_bytes:
                break
            yield np.frombuffer(payload, dtype=np.uint8).reshape(height, width, 3)
            count += 1
        _, stderr = process.communicate()
        if process.returncode:
            raise RuntimeError(f"ffmpeg frame decode failed for {path}: {stderr.decode(errors='replace')}")


def decode_audio_raw(path: str | Path, sample_rate: int, channels: int) -> np.ndarray:
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-i",
        str(path),
        "-map",
        "0:a:0",
        "-f",
        "s16le",
        "-acodec",
        "pcm_s16le",
        "-ar",
        str(sample_rate),
        "-ac",
        str(channels),
        "-",
    ]
    result = subprocess.run(cmd, check=False, capture_output=True)
    if result.returncode:
        raise RuntimeError(f"ffmpeg audio decode failed for {path}: {result.stderr.decode(errors='replace')}")
    pcm = np.frombuffer(result.stdout, dtype="<i2")
    if pcm.size % channels:
        pcm = pcm[: pcm.size - (pcm.size % channels)]
    return pcm.reshape(-1, channels).astype(np.float32) / 32768.0


def frame_md5s(path: str | Path) -> list[str]:
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-i",
        str(path),
        "-map",
        "0:v:0",
        "-f",
        "framemd5",
        "-",
    ]
    result = subprocess.run(cmd, check=False, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f"ffmpeg frame hash failed for {path}: {result.stderr}")
    hashes: list[str] = []
    for line in result.stdout.splitlines():
        if not line or line.startswith("#"):
            continue
        parts = [part.strip() for part in line.split(",")]
        if len(parts) >= 6:
            hashes.append(parts[-1])
    return hashes


def probe_media(path: str | Path) -> dict[str, Any]:
    cmd = ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)]
    result = subprocess.run(cmd, check=False, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f"ffprobe failed for {path}: {result.stderr}")
    return json.loads(result.stdout)


def frame_count_from_duration(duration_ticks: int, tick_hz: int, fps_num: int, fps_den: int) -> int:
    exact = duration_ticks * fps_num / (tick_hz * fps_den)
    rounded = int(round(exact))
    if not math.isclose(exact, rounded, rel_tol=0.0, abs_tol=1e-7):
        raise ValueError(f"stage duration {duration_ticks} ticks is not frame aligned at {fps_num}/{fps_den}")
    return rounded

