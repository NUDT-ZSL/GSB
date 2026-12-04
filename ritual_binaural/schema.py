"""房间几何 / 材质表 / 声源 / 听音点 / 事件时刻表的读取与校验。

所有坐标均为整数厘米；校验失败抛出 :class:`BusinessError` 并携带业务码，
调用方（CLI）在任何渲染动作之前完成全部校验。
"""

from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

from . import EVENTS_SCHEMA, OCTAVE_BANDS_HZ, ROOM_SCHEMA, SPEED_OF_SOUND_M_S
from .errors import (
    E_COORD_NOT_INTEGER,
    E_COORD_OUT_OF_BOUNDS,
    E_EVENT_SOURCE_UNKNOWN,
    E_EVENT_TRACK_MISMATCH,
    E_EVENTS_INVALID,
    E_MATERIAL_COEFFICIENT_INVALID,
    E_MATERIAL_UNREGISTERED,
    E_OVERRIDE_INVALID,
    E_ROOM_DIMENSION_INVALID,
    E_ROOM_FILE_NOT_FOUND,
    E_ROOM_INVALID_JSON,
    E_ROOM_SCHEMA_UNSUPPORTED,
    E_SAMPLE_RATE_MISMATCH,
    E_SURFACE_MISSING,
    E_TRACK_LOAD_FAILED,
    E_TRACK_NOT_FOUND,
    BusinessError,
)

SURFACE_KEYS = ("x_minus", "x_plus", "y_minus", "y_plus", "z_minus", "z_plus")
SURFACE_AXIS = {"x_minus": 0, "x_plus": 0, "y_minus": 1, "y_plus": 1, "z_minus": 2, "z_plus": 2}
# side=0 表示位于该轴 0 平面的面，side=1 表示位于 dimension 平面的面。
SURFACE_SIDE = {
    "x_minus": 0,
    "x_plus": 1,
    "y_minus": 0,
    "y_plus": 1,
    "z_minus": 0,
    "z_plus": 1,
}
AXIS_NAMES = ("x", "y", "z")

DEFAULT_RENDER_CONFIG: dict[str, Any] = {
    "early_window_ms": 80.0,
    "tail_decay_db": 60.0,
    "tail_min_seconds": 0.6,
    "tail_max_seconds": 8.0,
    "tail_onset_rms": 0.03,
    "head_radius_cm": 9.0,
    "ild_max_db": 10.0,
    "reflection_gain_mode": "one_minus_alpha",
    "dry_wet": 0.5,
    "early_gain": 0.7,
    "tail_gain": 0.35,
    "pre_delay_ms": 12.0,
    "master_ceiling": 0.97,
    "segment_count": 20,
    "conv_block_new": 2048,
}


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def load_json(path: str | Path, *, missing_code: str, invalid_code: str, what: str) -> dict[str, Any]:
    p = Path(path)
    if not p.is_file():
        raise BusinessError(missing_code, f"{what}文件不存在: {p}", {"path": str(p)})
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        raise BusinessError(invalid_code, f"{what}不是合法 JSON: {exc}", {"path": str(p)}) from exc
    if not isinstance(data, dict):
        raise BusinessError(invalid_code, f"{what}顶层必须是对象", {"path": str(p)})
    return data


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Material:
    material_id: str
    name: str
    version: str
    absorption: dict[str, float]

    def effective_alpha(self) -> float:
        """早期反射宽带等效吸声系数：六个倍频程带的算术平均。"""
        return float(np.mean([self.absorption[str(b)] for b in OCTAVE_BANDS_HZ]))


@dataclass(frozen=True)
class Surface:
    key: str
    name: str
    material_id: str

    @property
    def axis(self) -> int:
        return SURFACE_AXIS[self.key]

    @property
    def side(self) -> int:
        return SURFACE_SIDE[self.key]


@dataclass(frozen=True)
class SourceSpec:
    source_id: str
    name: str
    track: str
    position_cm: tuple[int, int, int]
    gain: float = 1.0
    dry_wet: float | None = None
    pre_delay_ms: float | None = None
    early_gain: float | None = None
    tail_gain: float | None = None


@dataclass(frozen=True)
class ListenerSpec:
    listener_id: str
    position_cm: tuple[int, int, int]
    facing_deg: float
    head_radius_cm: float


@dataclass(frozen=True)
class Event:
    event_id: str
    source_id: str
    track: str
    start_s: float
    gain: float
    label: str
    offset_s: float = 0.0
    duration_s: float | None = None


@dataclass
class Room:
    raw: dict[str, Any]
    path: Path | None
    schema: str
    name: str
    seed: int
    sample_rate: int
    c: float
    dims_cm: tuple[int, int, int]
    surfaces: dict[str, Surface]
    materials: dict[str, Material]
    listener: ListenerSpec
    sources: list[SourceSpec]
    render_config: dict[str, Any]

    def dims_array_cm(self) -> np.ndarray:
        return np.asarray(self.dims_cm, dtype=np.float64)

    def listener_array_cm(self) -> np.ndarray:
        return np.asarray(self.listener.position_cm, dtype=np.float64)

    def source_array_cm(self, source: SourceSpec) -> np.ndarray:
        return np.asarray(source.position_cm, dtype=np.float64)

    def material_version_hash(self) -> str:
        table = {
            mid: {"version": m.version, "absorption": m.absorption}
            for mid, m in sorted(self.materials.items())
        }
        return "matver_" + sha256_text(canonical_json(table))[:12]

    def fingerprint(self) -> str:
        """房间参数指纹：几何、面材质编号、吸声表、听音点、声源与渲染参数。"""
        payload = {
            "schema": self.schema,
            "sample_rate": self.sample_rate,
            "c": self.c,
            "dims_cm": list(self.dims_cm),
            "surfaces": {k: self.surfaces[k].material_id for k in SURFACE_KEYS},
            "materials": {
                mid: {"version": m.version, "absorption": m.absorption}
                for mid, m in sorted(self.materials.items())
            },
            "listener": {
                "position_cm": list(self.listener.position_cm),
                "facing_deg": self.listener.facing_deg,
                "head_radius_cm": self.listener.head_radius_cm,
            },
            "sources": [
                {
                    "source_id": s.source_id,
                    "track": s.track,
                    "position_cm": list(s.position_cm),
                    "gain": s.gain,
                    "dry_wet": s.dry_wet,
                    "pre_delay_ms": s.pre_delay_ms,
                    "early_gain": s.early_gain,
                    "tail_gain": s.tail_gain,
                }
                for s in self.sources
            ],
            "render_config": self.render_config,
            "seed": self.seed,
        }
        return "fp_" + sha256_text(canonical_json(payload))[:16]


def _validate_coord(value: Any, dims: tuple[int, int, int], what: str) -> tuple[int, int, int]:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise BusinessError(
            E_COORD_NOT_INTEGER,
            f"{what} 坐标必须是 [x, y, z] 三个整数厘米值",
            {"value": value},
        )
    coords: list[int] = []
    for axis, item in enumerate(value):
        if not _is_int(item):
            raise BusinessError(
                E_COORD_NOT_INTEGER,
                f"{what} 的 {AXIS_NAMES[axis]} 坐标必须是整数厘米（收到 {item!r}）",
                {"axis": AXIS_NAMES[axis], "value": item},
            )
        if item < 0 or item > dims[axis]:
            raise BusinessError(
                E_COORD_OUT_OF_BOUNDS,
                f"{what} 的 {AXIS_NAMES[axis]}={item} cm 越界，厅堂该轴范围为 [0, {dims[axis]}] cm",
                {"axis": AXIS_NAMES[axis], "value": item, "bounds": [0, dims[axis]]},
            )
        coords.append(item)
    return coords[0], coords[1], coords[2]  # type: ignore[return-value]


def room_from_dict(raw: dict[str, Any], path: str | Path | None = None) -> Room:
    schema = str(raw.get("schema", ROOM_SCHEMA))
    if schema != ROOM_SCHEMA:
        raise BusinessError(
            E_ROOM_SCHEMA_UNSUPPORTED,
            f"不支持的房间描述 schema: {schema}，期望 {ROOM_SCHEMA}",
            {"schema": schema},
        )

    dims_raw = raw.get("dimensions_cm")
    if not isinstance(dims_raw, dict):
        raise BusinessError(E_ROOM_DIMENSION_INVALID, "缺少 dimensions_cm 对象", {"value": dims_raw})
    dims: list[int] = []
    for axis in AXIS_NAMES:
        item = dims_raw.get(axis)
        if not _is_int(item) or item <= 0:
            raise BusinessError(
                E_ROOM_DIMENSION_INVALID,
                f"dimensions_cm.{axis} 必须是正整数厘米（收到 {item!r}）",
                {"axis": axis, "value": item},
            )
        dims.append(item)
    dims_tuple = (dims[0], dims[1], dims[2])

    sample_rate = raw.get("sample_rate")
    if not _is_int(sample_rate) or sample_rate <= 0:
        raise BusinessError(E_ROOM_DIMENSION_INVALID, "sample_rate 必须是正整数", {"value": sample_rate})

    c = float(raw.get("speed_of_sound_m_s", SPEED_OF_SOUND_M_S))
    if not (200.0 < c < 400.0):
        raise BusinessError(E_ROOM_DIMENSION_INVALID, "声速取值不合理", {"c": c})

    materials_raw = raw.get("materials")
    if not isinstance(materials_raw, dict) or not materials_raw:
        raise BusinessError(
            E_MATERIAL_COEFFICIENT_INVALID, "materials 必须是非空的材质吸声系数表", {}
        )
    materials: dict[str, Material] = {}
    for mid, mraw in materials_raw.items():
        if not isinstance(mraw, dict):
            raise BusinessError(
                E_MATERIAL_COEFFICIENT_INVALID, f"材质 {mid} 描述必须是对象", {"material_id": mid}
            )
        alpha_raw = mraw.get("absorption")
        if not isinstance(alpha_raw, dict):
            raise BusinessError(
                E_MATERIAL_COEFFICIENT_INVALID,
                f"材质 {mid} 缺少 absorption 系数表",
                {"material_id": mid},
            )
        alpha: dict[str, float] = {}
        for band in OCTAVE_BANDS_HZ:
            key = str(band) if str(band) in alpha_raw else band
            if key not in alpha_raw:
                raise BusinessError(
                    E_MATERIAL_COEFFICIENT_INVALID,
                    f"材质 {mid} 缺少倍频程带 {band} Hz 的吸声系数",
                    {"material_id": mid, "band_hz": band},
                )
            value = alpha_raw[key]
            try:
                a = float(value)
            except (TypeError, ValueError) as exc:
                raise BusinessError(
                    E_MATERIAL_COEFFICIENT_INVALID,
                    f"材质 {mid} 的 {band} Hz 吸声系数不是数值: {value!r}",
                    {"material_id": mid, "band_hz": band},
                ) from exc
            if not (0.0 <= a <= 1.0):
                raise BusinessError(
                    E_MATERIAL_COEFFICIENT_INVALID,
                    f"材质 {mid} 的 {band} Hz 吸声系数 {a} 超出 [0,1]",
                    {"material_id": mid, "band_hz": band, "value": a},
                )
            alpha[str(band)] = a
        materials[str(mid)] = Material(
            material_id=str(mid),
            name=str(mraw.get("name", mid)),
            version=str(mraw.get("version", "v0")),
            absorption=alpha,
        )

    surfaces_raw = raw.get("surfaces")
    if not isinstance(surfaces_raw, dict):
        raise BusinessError(E_SURFACE_MISSING, "缺少 surfaces 各面材质编号映射", {})
    surfaces: dict[str, Surface] = {}
    for key in SURFACE_KEYS:
        sraw = surfaces_raw.get(key)
        if not isinstance(sraw, dict):
            raise BusinessError(
                E_SURFACE_MISSING, f"缺少面 {key} 的材质描述", {"surface": key}
            )
        mid = sraw.get("material_id")
        if not isinstance(mid, str) or mid not in materials:
            raise BusinessError(
                E_MATERIAL_UNREGISTERED,
                f"面 {key} 引用了未登记的材质编号 {mid!r}；已登记: {sorted(materials)}",
                {"surface": key, "material_id": mid, "registered": sorted(materials)},
            )
        surfaces[key] = Surface(key=key, name=str(sraw.get("name", key)), material_id=mid)
    extra = set(surfaces_raw) - set(SURFACE_KEYS)
    if extra:
        raise BusinessError(E_SURFACE_MISSING, f"存在未知面键: {sorted(extra)}", {"extra": sorted(extra)})

    listener_raw = raw.get("listener")
    if not isinstance(listener_raw, dict):
        raise BusinessError(E_COORD_NOT_INTEGER, "缺少 listener 听音点描述", {})
    listener_pos = _validate_coord(
        listener_raw.get("position_cm"), dims_tuple, "听音点 listener"
    )
    facing = float(listener_raw.get("facing_deg", 0.0))
    head_radius = float(listener_raw.get("head_radius_cm", DEFAULT_RENDER_CONFIG["head_radius_cm"]))
    if not (3.0 <= head_radius <= 25.0):
        raise BusinessError(E_ROOM_DIMENSION_INVALID, "head_radius_cm 取值不合理", {"value": head_radius})
    listener = ListenerSpec(
        listener_id=str(listener_raw.get("id", "listener")),
        position_cm=listener_pos,
        facing_deg=facing % 360.0,
        head_radius_cm=head_radius,
    )

    sources_raw = raw.get("sources")
    if not isinstance(sources_raw, list) or not sources_raw:
        raise BusinessError(E_COORD_NOT_INTEGER, "sources 必须是非空数组", {})
    sources: list[SourceSpec] = []
    seen_ids: set[str] = set()
    for idx, sraw in enumerate(sources_raw):
        if not isinstance(sraw, dict):
            raise BusinessError(E_COORD_NOT_INTEGER, f"第 {idx} 个声源描述不是对象", {"index": idx})
        sid = str(sraw.get("id", "")).strip()
        if not sid:
            raise BusinessError(E_COORD_NOT_INTEGER, f"第 {idx} 个声源缺少 id", {"index": idx})
        if sid in seen_ids:
            raise BusinessError(E_COORD_NOT_INTEGER, f"声源 id 重复: {sid}", {"source_id": sid})
        seen_ids.add(sid)
        pos = _validate_coord(sraw.get("position_cm"), dims_tuple, f"声源 {sid}")
        track = str(sraw.get("track", "")).strip()
        if not track:
            raise BusinessError(E_TRACK_NOT_FOUND, f"声源 {sid} 缺少 track 文件名", {"source_id": sid})
        if "/" in track or "\\" in track or ".." in Path(track).parts:
            raise BusinessError(
                E_TRACK_NOT_FOUND, f"声源 {sid} 的 track 只能是 tracks 目录内的文件名: {track}",
                {"source_id": sid, "track": track},
            )
        gain = float(sraw.get("gain", 1.0))
        if not (0.0 <= gain <= 4.0):
            raise BusinessError(E_ROOM_DIMENSION_INVALID, f"声源 {sid} gain 超出 [0,4]", {"gain": gain})

        def _opt_float(name: str) -> float | None:
            value = sraw.get(name)
            return None if value is None else float(value)

        sources.append(
            SourceSpec(
                source_id=sid,
                name=str(sraw.get("name", sid)),
                track=track,
                position_cm=pos,
                gain=gain,
                dry_wet=_opt_float("dry_wet"),
                pre_delay_ms=_opt_float("pre_delay_ms"),
                early_gain=_opt_float("early_gain"),
                tail_gain=_opt_float("tail_gain"),
            )
        )

    render_config = dict(DEFAULT_RENDER_CONFIG)
    render_config.update(raw.get("render", {}) if isinstance(raw.get("render"), dict) else {})
    if not (0.01 <= float(render_config["early_window_ms"]) <= 2000.0):
        raise BusinessError(
            E_ROOM_DIMENSION_INVALID,
            "render.early_window_ms 取值不合理",
            {"value": render_config["early_window_ms"]},
        )
    if render_config["reflection_gain_mode"] not in ("one_minus_alpha", "sqrt_energy"):
        raise BusinessError(
            E_OVERRIDE_INVALID,
            "render.reflection_gain_mode 只能是 one_minus_alpha 或 sqrt_energy",
            {"value": render_config["reflection_gain_mode"]},
        )

    seed = raw.get("seed", 20261205)
    if not _is_int(seed):
        raise BusinessError(E_ROOM_DIMENSION_INVALID, "seed 必须是整数", {"value": seed})

    return Room(
        raw=raw,
        path=Path(path) if path else None,
        schema=schema,
        name=str(raw.get("name", "未命名厅堂")),
        seed=int(seed),
        sample_rate=sample_rate,
        c=c,
        dims_cm=dims_tuple,
        surfaces=surfaces,
        materials=materials,
        listener=listener,
        sources=sources,
        render_config=render_config,
    )


def load_room(path: str | Path) -> Room:
    raw = load_json(
        path,
        missing_code=E_ROOM_FILE_NOT_FOUND,
        invalid_code=E_ROOM_INVALID_JSON,
        what="房间几何描述文件",
    )
    return room_from_dict(raw, path=path)


def load_events(path: str | Path, room: Room, tracks_dir: str | Path) -> list[Event]:
    raw = load_json(
        path,
        missing_code=E_EVENTS_INVALID,
        invalid_code=E_EVENTS_INVALID,
        what="事件时刻表",
    )
    if str(raw.get("schema", EVENTS_SCHEMA)) != EVENTS_SCHEMA:
        raise BusinessError(
            E_EVENTS_INVALID,
            f"不支持的事件表 schema: {raw.get('schema')}，期望 {EVENTS_SCHEMA}",
            {"schema": raw.get("schema")},
        )
    events_raw = raw.get("events")
    if not isinstance(events_raw, list) or not events_raw:
        raise BusinessError(E_EVENTS_INVALID, "events 必须是非空数组", {})
    source_by_id = {s.source_id: s for s in room.sources}
    tracks_root = Path(tracks_dir)
    events: list[Event] = []
    seen_event_ids: set[str] = set()
    for idx, eraw in enumerate(events_raw):
        if not isinstance(eraw, dict):
            raise BusinessError(E_EVENTS_INVALID, f"第 {idx} 个事件不是对象", {"index": idx})
        eid = str(eraw.get("event_id", "")).strip()
        if not eid or eid in seen_event_ids:
            raise BusinessError(E_EVENTS_INVALID, f"事件 id 缺失或重复: {eid!r}", {"index": idx})
        seen_event_ids.add(eid)
        sid = str(eraw.get("source_id", ""))
        if sid not in source_by_id:
            raise BusinessError(
                E_EVENT_SOURCE_UNKNOWN,
                f"事件 {eid} 引用了房间中不存在的声源 {sid!r}",
                {"event_id": eid, "source_id": sid, "known": sorted(source_by_id)},
            )
        source = source_by_id[sid]
        track = str(eraw.get("track", source.track))
        if track != source.track:
            raise BusinessError(
                E_EVENT_TRACK_MISMATCH,
                f"事件 {eid} 的 track={track} 与声源 {sid} 登记的 track={source.track} 不一致",
                {"event_id": eid, "event_track": track, "source_track": source.track},
            )
        track_path = tracks_root / track
        if not track_path.is_file():
            raise BusinessError(
                E_TRACK_NOT_FOUND,
                f"事件 {eid} 的干声文件不存在: {track_path}",
                {"event_id": eid, "path": str(track_path)},
            )
        try:
            info = sf.info(str(track_path))
        except Exception as exc:  # soundfile 对坏文件抛 RuntimeError
            raise BusinessError(
                E_TRACK_LOAD_FAILED, f"干声文件无法读取: {track_path}: {exc}", {"path": str(track_path)}
            ) from exc
        if info.samplerate != room.sample_rate:
            raise BusinessError(
                E_SAMPLE_RATE_MISMATCH,
                f"干声 {track} 采样率 {info.samplerate} Hz 与房间声明 {room.sample_rate} Hz 不一致",
                {
                    "track": track,
                    "track_sample_rate": info.samplerate,
                    "room_sample_rate": room.sample_rate,
                },
            )
        start_s = float(eraw.get("start_s", 0.0))
        if start_s < 0:
            raise BusinessError(E_EVENTS_INVALID, f"事件 {eid} start_s 不能为负", {"event_id": eid})
        offset_s = float(eraw.get("offset_s", 0.0))
        duration_s = eraw.get("duration_s")
        duration_s = None if duration_s is None else float(duration_s)
        if offset_s < 0 or (duration_s is not None and duration_s <= 0):
            raise BusinessError(E_EVENTS_INVALID, f"事件 {eid} 的 offset/duration 非法", {"event_id": eid})
        gain = float(eraw.get("gain", 1.0))
        events.append(
            Event(
                event_id=eid,
                source_id=sid,
                track=track,
                start_s=start_s,
                gain=gain,
                label=str(eraw.get("label", eid)),
                offset_s=offset_s,
                duration_s=duration_s,
            )
        )
    return events


def verify_all_track_rates(room: Room, tracks_dir: str | Path) -> dict[str, int]:
    """对房间登记的全部声源干声做存在性与采样率校验（事件表之外也覆盖）。"""
    tracks_root = Path(tracks_dir)
    rates: dict[str, int] = {}
    for source in room.sources:
        path = tracks_root / source.track
        if not path.is_file():
            raise BusinessError(E_TRACK_NOT_FOUND, f"声源 {source.source_id} 的干声不存在: {path}",
                                {"source_id": source.source_id, "path": str(path)})
        try:
            info = sf.info(str(path))
        except Exception as exc:
            raise BusinessError(E_TRACK_LOAD_FAILED, f"干声无法读取: {path}: {exc}",
                                {"path": str(path)}) from exc
        if info.samplerate != room.sample_rate:
            raise BusinessError(
                E_SAMPLE_RATE_MISMATCH,
                f"声源 {source.source_id} 的干声 {source.track} 采样率 {info.samplerate} != {room.sample_rate}",
                {"track": source.track, "track_sample_rate": info.samplerate,
                 "room_sample_rate": room.sample_rate},
            )
        rates[source.track] = info.samplerate
    return rates


def apply_material_override(
    base_room: Room, override_path: str | Path
) -> tuple[Room, dict[str, Any]]:
    """把研究员的单面材质修改叠加到房间参数上，返回新 Room 与修改清单。

    override 支持两种写法：
    - ``{"surfaces": {"z_plus": {"absorption": {"1000": 0.42}}}}``：修改某面当前
      材质在指定频带的系数（未列出的频带保留），并把该材质版本号推进；
    - ``{"materials": {"mat_stone_floor": {"absorption": {...}, "version": "..."}}}``：
      直接改材质表。
    """
    override = load_json(
        override_path,
        missing_code=E_OVERRIDE_INVALID,
        invalid_code=E_OVERRIDE_INVALID,
        what="材质修改文件",
    )
    if not isinstance(override, dict):
        raise BusinessError(E_OVERRIDE_INVALID, "材质修改文件顶层必须是对象", {})
    raw = copy.deepcopy(base_room.raw)
    raw.setdefault("materials", {})
    changed_surfaces: list[str] = []
    changed_materials: list[str] = []
    band_deltas: list[dict[str, Any]] = []
    new_version = "v2-" + sha256_text(canonical_json(override))[:8]

    surfaces_ov = override.get("surfaces", {})
    if surfaces_ov is not None and not isinstance(surfaces_ov, dict):
        raise BusinessError(E_OVERRIDE_INVALID, "override.surfaces 必须是对象", {})
    for surface_key, edit in (surfaces_ov or {}).items():
        if surface_key not in SURFACE_KEYS:
            raise BusinessError(
                E_OVERRIDE_INVALID, f"override 包含未知面键 {surface_key!r}",
                {"known": list(SURFACE_KEYS)},
            )
        if not isinstance(edit, dict):
            raise BusinessError(E_OVERRIDE_INVALID, f"面 {surface_key} 的修改必须是对象", {"surface": surface_key})
        mid = raw["surfaces"][surface_key]["material_id"]
        mat = raw["materials"].setdefault(mid, {"name": mid, "absorption": {}})
        abs_edit = edit.get("absorption", {})
        if not isinstance(abs_edit, dict):
            raise BusinessError(E_OVERRIDE_INVALID, f"面 {surface_key} 的 absorption 必须是对象", {})
        for band_key, value in abs_edit.items():
            band = int(band_key)
            if band not in OCTAVE_BANDS_HZ:
                raise BusinessError(
                    E_OVERRIDE_INVALID, f"未知频带 {band_key!r}，支持 {list(OCTAVE_BANDS_HZ)}",
                    {"band": band_key},
                )
            a = float(value)
            if not (0.0 <= a <= 1.0):
                raise BusinessError(E_MATERIAL_COEFFICIENT_INVALID,
                                     f"修改后的吸声系数 {a} 超出 [0,1]", {"value": a})
            old = float(mat["absorption"].get(str(band), mat["absorption"].get(band, 0.0)))
            mat["absorption"][str(band)] = a
            band_deltas.append({"surface": surface_key, "material_id": mid,
                                "band_hz": band, "old": old, "new": a})
        mat["version"] = edit.get("material_version", new_version)
        changed_surfaces.append(surface_key)
        if mid not in changed_materials:
            changed_materials.append(mid)

    materials_ov = override.get("materials", {})
    if materials_ov is not None and not isinstance(materials_ov, dict):
        raise BusinessError(E_OVERRIDE_INVALID, "override.materials 必须是对象", {})
    for mid, edit in (materials_ov or {}).items():
        if mid not in raw["materials"]:
            raise BusinessError(
                E_MATERIAL_UNREGISTERED, f"override 尝试修改未登记材质 {mid!r}",
                {"registered": sorted(raw["materials"])},
            )
        if not isinstance(edit, dict):
            raise BusinessError(E_OVERRIDE_INVALID, f"材质 {mid} 的修改必须是对象", {"material_id": mid})
        abs_edit = edit.get("absorption", {})
        for band_key, value in abs_edit.items():
            band = int(band_key)
            if band not in OCTAVE_BANDS_HZ:
                raise BusinessError(E_OVERRIDE_INVALID, f"未知频带 {band_key!r}", {"band": band_key})
            a = float(value)
            if not (0.0 <= a <= 1.0):
                raise BusinessError(E_MATERIAL_COEFFICIENT_INVALID,
                                     f"修改后的吸声系数 {a} 超出 [0,1]", {"value": a})
            old = float(raw["materials"][mid]["absorption"].get(str(band), 0.0))
            raw["materials"][mid]["absorption"][str(band)] = a
            band_deltas.append({"surface": None, "material_id": mid,
                                "band_hz": band, "old": old, "new": a})
        if "version" in edit:
            raw["materials"][mid]["version"] = str(edit["version"])
        else:
            raw["materials"][mid]["version"] = new_version
        if mid not in changed_materials:
            changed_materials.append(mid)

    if not changed_surfaces and not changed_materials:
        raise BusinessError(E_OVERRIDE_INVALID, "材质修改文件没有任何有效修改", {"path": str(override_path)})

    edited_room = room_from_dict(raw, path=base_room.path)
    edit_info = {
        "override_path": str(Path(override_path).resolve()),
        "changed_surfaces": changed_surfaces,
        "changed_materials": changed_materials,
        "band_deltas": band_deltas,
        "new_material_version": new_version,
    }
    return edited_room, edit_info
