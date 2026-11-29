from __future__ import annotations

import hashlib
import json
import math
import shutil
import subprocess
from pathlib import Path
from typing import Any

import imageio.v2 as imageio
import imageio_ffmpeg
import numpy as np

from .utils import round_number


class MediaError(RuntimeError):
    pass


def ffmpeg_executable() -> str:
    return imageio_ffmpeg.get_ffmpeg_exe()


def ffprobe_executable() -> str | None:
    return shutil.which("ffprobe")


def _run(command: list[str], timeout: int = 300) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        raise MediaError(f"command failed ({result.returncode}): {' '.join(command)}\n{detail[-2000:]}")
    return result


def probe_video(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise MediaError(f"video does not exist: {path}")
    executable = ffprobe_executable()
    if executable:
        result = _run(
            [
                executable,
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-count_frames",
                "-show_entries",
                "stream=nb_read_frames,avg_frame_rate,width,height,duration",
                "-show_entries",
                "format=duration",
                "-of",
                "json",
                str(path),
            ]
        )
        payload = json.loads(result.stdout)
        streams = payload.get("streams") or []
        if not streams:
            raise MediaError(f"video has no stream: {path}")
        stream = streams[0]
        rate = stream.get("avg_frame_rate", "0/1")
        numerator, denominator = (int(part) for part in rate.split("/", 1))
        fps = numerator / denominator if denominator else 0.0
        duration = float(
            stream.get("duration") or payload.get("format", {}).get("duration") or 0.0
        )
        return {
            "frame_count": int(stream.get("nb_read_frames") or 0),
            "fps": round_number(fps),
            "width": int(stream.get("width") or 0),
            "height": int(stream.get("height") or 0),
            "duration_s": round_number(duration),
        }

    try:
        frame_count, duration = imageio_ffmpeg.count_frames_and_secs(str(path))
    except Exception as error:  # pragma: no cover - fallback for minimal installs
        raise MediaError(f"could not probe video: {path}: {error}") from error
    reader = imageio.get_reader(str(path))
    metadata = reader.get_meta_data()
    reader.close()
    return {
        "frame_count": int(frame_count),
        "fps": round_number(float(metadata.get("fps", 0.0))),
        "width": int(metadata.get("size", (0, 0))[0]),
        "height": int(metadata.get("size", (0, 0))[1]),
        "duration_s": round_number(float(duration)),
    }


def transcode_clip(
    source: Path,
    destination: Path,
    start_s: float,
    duration_s: float,
    width: int,
    height: int,
    fps: int,
    bitrate_kbps: int,
) -> dict[str, Any]:
    destination.parent.mkdir(parents=True, exist_ok=True)
    maxrate = max(64, int(round(bitrate_kbps * 1.15)))
    buffer = max(128, bitrate_kbps * 2)
    filter_graph = (
        f"fps={fps},"
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1"
    )
    command = [
        ffmpeg_executable(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(source),
        "-ss",
        f"{start_s:.6f}",
        "-t",
        f"{duration_s:.6f}",
        "-vf",
        filter_graph,
        "-an",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-threads",
        "1",
        "-flags:v",
        "+bitexact",
        "-fflags",
        "+bitexact",
        "-b:v",
        f"{bitrate_kbps}k",
        "-maxrate",
        f"{maxrate}k",
        "-bufsize",
        f"{buffer}k",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(destination),
    ]
    _run(command)
    probe = probe_video(destination)
    return {
        "ffmpeg_args": command[1:],
        "source_start_s": round_number(start_s),
        "requested_duration_s": round_number(duration_s),
        "target_width": width,
        "target_height": height,
        "target_fps": fps,
        "target_bitrate_kbps": bitrate_kbps,
        "maxrate_kbps": maxrate,
        "bufsize_kbps": buffer,
        "codec": "libx264",
        "pixel_format": "yuv420p",
        "encoded_frame_count": probe["frame_count"],
        "encoded_duration_s": probe["duration_s"],
        "encoded_fps": probe["fps"],
    }


def decoded_frame_hashes(path: Path, sample_count: int | None = None) -> list[dict[str, Any]]:
    reader = imageio.get_reader(str(path))
    try:
        metadata = reader.get_meta_data()
        raw_frame_count = metadata.get("nframes")
        try:
            frame_count = int(raw_frame_count) if raw_frame_count is not None else 0
            finite_count = math.isfinite(float(raw_frame_count))
        except (OverflowError, TypeError, ValueError):
            frame_count = 0
            finite_count = False
        if frame_count <= 0 or not finite_count:
            frame_count = 0
        if frame_count <= 0:
            frame_count = probe_video(path)["frame_count"]
        if frame_count <= 0:
            return []
        if sample_count is None or frame_count <= sample_count:
            indices = list(range(frame_count))
        else:
            indices = sorted(
                {
                    int(round(index))
                    for index in np.linspace(0, frame_count - 1, sample_count)
                }
            )
        hashes = []
        for index in indices:
            frame = np.asarray(reader.get_data(index))
            payload = frame.tobytes(order="C")
            hashes.append(
                {
                    "frame_index": index,
                    "sha256": hashlib.sha256(payload).hexdigest(),
                    "shape": list(frame.shape),
                    "dtype": str(frame.dtype),
                }
            )
        return hashes
    finally:
        reader.close()


def assemble_timeline(
    clip_paths: list[Path],
    durations_s: list[float],
    transition_s: float,
    zone_windows: list[dict[str, Any]],
    destination: Path,
    width: int,
    height: int,
    fps: int,
    bitrate_kbps: int,
) -> dict[str, Any]:
    if not clip_paths:
        raise MediaError("timeline has no clips")
    if len(clip_paths) != len(durations_s):
        raise MediaError("clip and duration counts differ")

    command = [ffmpeg_executable(), "-hide_banner", "-loglevel", "error", "-y"]
    for path in clip_paths:
        command.extend(["-i", str(path)])

    filters: list[str] = []
    for index in range(len(clip_paths)):
        filters.append(f"[{index}:v]settb=AVTB,setpts=PTS-STARTPTS[v{index}]")

    current = "[v0]"
    if transition_s <= 0.0 and len(clip_paths) > 1:
        stream_inputs = "".join(f"[v{index}]" for index in range(len(clip_paths)))
        filters.append(
            f"{stream_inputs}concat=n={len(clip_paths)}:v=1:a=0[vconcat]"
        )
        current = "[vconcat]"
    else:
        cumulative = float(durations_s[0])
        for index in range(1, len(clip_paths)):
            offset = max(0.0, cumulative - transition_s)
            output = f"[x{index}]"
            filters.append(
                f"{current}[v{index}]xfade=transition=fade:duration={transition_s:.6f}:offset={offset:.6f}{output}"
            )
            current = output
            cumulative = cumulative + durations_s[index] - transition_s

    font_candidates = [
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        Path("/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf"),
    ]
    font_path = next((path for path in font_candidates if path.is_file()), None)
    if font_path is not None:
        label_filters = []
        for window in zone_windows:
            start = max(0.0, float(window["marker_start_s"]))
            end = max(start, float(window["marker_end_s"]))
            label = str(window["label"]).replace("'", "")
            label_filters.append(
                "drawtext="
                f"fontfile='{font_path}':text='{label}':"
                "x=18:y=18:fontsize=24:fontcolor=white:"
                "box=1:boxcolor=black@0.55:boxborderw=8:"
                f"enable='between(t,{start:.6f},{end:.6f})'"
            )
        filters.append(f"{current}{','.join(label_filters)}[vout]")
        current = "[vout]"

    destination.parent.mkdir(parents=True, exist_ok=True)
    command.extend(
        [
            "-filter_complex",
            ";".join(filters),
            "-map",
            current,
            "-an",
            "-r",
            str(fps),
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-threads",
            "1",
            "-flags:v",
            "+bitexact",
            "-fflags",
            "+bitexact",
            "-map_metadata",
            "-1",
            "-b:v",
            f"{bitrate_kbps}k",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(destination),
        ]
    )
    _run(command, timeout=900)
    probe = probe_video(destination)
    return {
        "ffmpeg_args": command[1:],
        "filter_complex": ";".join(filters),
        "transition_duration_s": round_number(transition_s),
        "probe": probe,
    }
