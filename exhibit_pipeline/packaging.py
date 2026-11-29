from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import numpy as np

from .audio import StageAudioResult
from .geometry import GeometryPlan, iter_geometry_frames
from .media import write_pcm16_raw, write_pcm16_wav
from .timeline import StagePlan
from .util import ensure_dir, sha256_file


def encode_stage_segment(
    video_path: str | Path,
    wav_path: str | Path,
    stage: StagePlan,
    audio: StageAudioResult,
    geometry: GeometryPlan,
    terminal: dict[str, Any],
    video_kbps: int,
    temp_dir: str | Path,
    target_fps: str = "30",
) -> Path:
    target = Path(video_path)
    ensure_dir(target.parent)
    write_pcm16_wav(wav_path, audio.samples, audio.sample_rate, audio.channels)
    temp_root = ensure_dir(temp_dir)
    part = target.with_suffix(target.suffix + ".part")
    if part.exists():
        part.unlink()
    audio_raw = temp_root / f"{stage.stage_id}.{audio.terminal_id}.s16le"
    stderr_path = temp_root / f"{stage.stage_id}.{audio.terminal_id}.ffmpeg.log"
    write_pcm16_raw(audio_raw, audio.samples)

    profile = str(terminal.get("profile", "high"))
    x264_preset = str(terminal.get("x264_preset", "ultrafast"))
    bitrate = max(50, int(video_kbps))
    command = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s:v",
        f"{geometry.target_width}x{geometry.target_height}",
        "-r",
        target_fps,
        "-i",
        "pipe:0",
        "-f",
        "s16le",
        "-ar",
        str(audio.sample_rate),
        "-ac",
        str(audio.channels),
        "-ch_layout",
        audio.layout,
        "-i",
        str(audio_raw),
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-c:v",
        "libx264",
        "-preset",
        x264_preset,
        "-profile:v",
        profile,
        "-pix_fmt",
        "yuv420p",
        "-b:v",
        f"{bitrate}k",
        "-maxrate",
        f"{bitrate}k",
        "-bufsize",
        f"{max(100, bitrate * 2)}k",
        "-g",
        "30",
        "-keyint_min",
        "30",
        "-sc_threshold",
        "0",
        "-threads",
        "1",
        "-c:a",
        "aac",
        "-b:a",
        f"{int(terminal.get('audio_kbps', 128))}k",
        "-ar",
        str(audio.sample_rate),
        "-ac",
        str(audio.channels),
        "-frames:v",
        str(len(stage.output_frames)),
        "-shortest",
        "-movflags",
        "+faststart",
        "-video_track_timescale",
        "90000",
        "-fflags",
        "+bitexact",
        "-flags:v",
        "+bitexact",
        "-flags:a",
        "+bitexact",
        "-map_metadata",
        "-1",
        "-f",
        "mp4",
        str(part),
    ]
    with stderr_path.open("wb") as log:
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log)
        assert process.stdin is not None
        try:
            for frame in iter_geometry_frames(stage, geometry):
                process.stdin.write(np.ascontiguousarray(frame).tobytes())
        except BrokenPipeError:
            pass
        finally:
            try:
                process.stdin.close()
            except BrokenPipeError:
                pass
        return_code = process.wait()
    if return_code:
        message = stderr_path.read_text(encoding="utf-8", errors="replace")
        raise RuntimeError(f"ffmpeg failed for {target.name}: {message}")
    os.replace(part, target)
    try:
        audio_raw.unlink()
    except FileNotFoundError:
        pass
    return target


def concat_program(segment_paths: list[Path], output_path: str | Path, temp_dir: str | Path) -> Path:
    target = Path(output_path)
    ensure_dir(target.parent)
    part = target.with_suffix(target.suffix + ".part")
    list_path = Path(temp_dir) / "concat.txt"
    with list_path.open("w", encoding="utf-8") as handle:
        for path in segment_paths:
            escaped = str(path.resolve()).replace("'", "'\\''")
            handle.write(f"file '{escaped}'\n")
    command = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(list_path),
        "-map",
        "0:v:0",
        "-map",
        "0:a:0",
        "-c",
        "copy",
        "-movflags",
        "+faststart",
        "-fflags",
        "+bitexact",
        "-flags:v",
        "+bitexact",
        "-flags:a",
        "+bitexact",
        "-map_metadata",
        "-1",
        "-f",
        "mp4",
        str(part),
    ]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f"program concat failed: {result.stderr}")
    os.replace(part, target)
    return target


def copy_reusable(source: str | Path, target: str | Path, expected_sha256: str) -> None:
    source_path = Path(source)
    target_path = Path(target)
    if not source_path.exists():
        raise FileNotFoundError(source_path)
    actual = sha256_file(source_path)
    if actual != expected_sha256:
        raise ValueError(f"reuse hash mismatch for {source_path}: {actual} != {expected_sha256}")
    ensure_dir(target_path.parent)
    # A hard link gives byte-for-byte reuse without a second copy; fall back to
    # copy2 for filesystems that disallow links.
    try:
        if target_path.exists():
            target_path.unlink()
        os.link(source_path, target_path)
    except OSError:
        shutil.copy2(source_path, target_path)

