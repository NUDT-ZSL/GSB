"""逐构件平滑法线 + 切线基的版本快照与版本比对（要求 8）。

快照为确定性 NPZ（固定 zip 时间戳与压缩级别），同一内容跨进程写出的
文件 SHA256 完全一致；manifest 同时记录数组内容哈希，比对时给出
逐构件法线/切线变化量与更新清单。
"""
from __future__ import annotations

import hashlib
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from . import config
from .normalmap import angle_between_deg

SNAPSHOT_ARRAYS = ["N_smooth", "neighbor_area", "neighbor_tri_count",
                   "T", "B", "Ntri", "basis_det", "basis_valid"]


def array_content_hash(arr: np.ndarray) -> str:
    a = np.asarray(arr)
    h = hashlib.sha256()
    h.update(str(a.dtype).encode())
    h.update(repr(a.shape).encode())
    h.update(np.ascontiguousarray(a).tobytes())
    return h.hexdigest()


def write_deterministic_npz(path: str | Path, arrays: dict[str, np.ndarray]) -> None:
    """写出字节级确定性的 .npz（ZipInfo 时间固定为 1980-01-01）。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED,
                         compresslevel=6) as zf:
        for key in sorted(arrays):
            arr = np.asarray(arrays[key])
            buf = arr.tobytes(order="C")
            # .npy 头:  magic \\x93NUMPY, version 1.0, header len, dict
            header = {"descr": arr.dtype.str, "fortran_order": False,
                      "shape": arr.shape}
            header_str = repr(header).encode("latin1")
            header_len = len(header_str) + 1
            pad = (64 - (10 + header_len) % 64) % 64
            header_str = header_str + b" " * pad + b"\n"
            npy = b"\x93NUMPY\x01\x00" + np.uint16(len(header_str)).tobytes() \
                + header_str + buf
            zi = zipfile.ZipInfo(filename=f"{key}.npy",
                                 date_time=(1980, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(zi, npy)


def read_npz_arrays(path: str | Path) -> dict[str, np.ndarray]:
    with np.load(path) as data:
        return {k: data[k] for k in data.files}


def write_snapshot(snap_dir: str | Path, version: str, scene,
                   smooth_by_comp: dict, bases_by_comp: dict,
                   note: str = "") -> dict[str, Any]:
    root = Path(snap_dir) / version
    root.mkdir(parents=True, exist_ok=True)
    manifest = {"version": version, "seed": scene.seed,
                 "sample_version": scene.version,
                 "created_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                 "generator_version": "dougong-sample-1.0", "note": note,
                 "components": {}}
    for comp in scene.components:
        cid = comp.cid
        n_smooth, area, count = smooth_by_comp[cid]
        tb = bases_by_comp[cid]
        arrays = {
            "N_smooth": n_smooth.astype(np.float64),
            "neighbor_area": area.astype(np.float64),
            "neighbor_tri_count": count.astype(np.int64),
            "T": tb.T.astype(np.float64), "B": tb.B.astype(np.float64),
            "Ntri": tb.Ntri.astype(np.float64),
            "basis_det": tb.det.astype(np.float64),
            "basis_valid": tb.valid.astype(np.uint8),
        }
        npz_path = root / f"snap_{cid}.npz"
        write_deterministic_npz(npz_path, arrays)
        file_sha = hashlib.sha256(npz_path.read_bytes()).hexdigest()
        manifest["components"][cid] = {
            "file": f"snap_{cid}.npz", "file_sha256": file_sha,
            "n_vertices": int(len(comp.V)), "n_triangles": int(len(comp.F)),
            "content_hashes": {k: array_content_hash(v) for k, v in arrays.items()},
        }
    (root / "snapshot_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def load_manifest(snap_dir: str | Path, version: str) -> dict[str, Any]:
    return json.loads((Path(snap_dir) / version / "snapshot_manifest.json")
                      .read_text(encoding="utf-8"))


def _max_angle(a: np.ndarray, b: np.ndarray) -> tuple[float, float, int]:
    ang = angle_between_deg(a, b)
    changed = int(np.sum(ang > config.SNAPSHOT_CHANGE_ANGLE_DEG))
    return float(np.max(ang)), float(np.mean(ang)), changed


def diff_snapshots(snap_dir: str | Path, version_a: str, version_b: str
                   ) -> dict[str, Any]:
    """比对两个版本快照，返回逐构件变化量与更新清单。"""
    man_a = load_manifest(snap_dir, version_a)
    man_b = load_manifest(snap_dir, version_b)
    cids = list(man_a["components"].keys())
    rows = []
    updated = []
    unchanged = []
    for cid in cids:
        pa = Path(snap_dir) / version_a / man_a["components"][cid]["file"]
        pb = Path(snap_dir) / version_b / man_b["components"][cid]["file"]
        aa = read_npz_arrays(pa)
        bb = read_npz_arrays(pb)
        file_same = man_a["components"][cid]["file_sha256"] == \
            man_b["components"][cid]["file_sha256"]
        hash_same = man_a["components"][cid]["content_hashes"] == \
            man_b["components"][cid]["content_hashes"]
        n_max, n_mean, n_chg = _max_angle(aa["N_smooth"], bb["N_smooth"])
        t_max, t_mean, t_chg = _max_angle(aa["T"], bb["T"])
        b_max, b_mean, b_chg = _max_angle(aa["B"], bb["B"])
        det_changed = int(np.sum(aa["basis_det"] != bb["basis_det"]))
        row = {
            "component": cid,
            "file_hash_identical": int(file_same),
            "content_hash_identical": int(hash_same),
            "normal_max_angle_deg": round(n_max, 4),
            "normal_mean_angle_deg": round(n_mean, 5),
            "normal_changed_vertices": n_chg,
            "tangent_T_max_angle_deg": round(t_max, 4),
            "tangent_T_changed_triangles": t_chg,
            "binormal_B_max_angle_deg": round(b_max, 4),
            "binormal_B_changed_triangles": b_chg,
            "basis_det_changed_triangles": det_changed,
            "updated": int(not hash_same),
        }
        rows.append(row)
        if row["updated"]:
            updated.append(cid)
        else:
            unchanged.append(cid)
    return {
        "version_a": version_a, "version_b": version_b,
        "rows": rows, "updated_components": updated,
        "unchanged_components": unchanged,
        "all_unchanged_files_byte_identical": all(r["file_hash_identical"] for r in rows if not r["updated"]),
    }


def snapshot_hash_fingerprint(scene, smooth_by_comp: dict, bases_by_comp: dict) -> dict[str, str]:
    """不写盘计算当前几何快照内容指纹（用于贴图替换场景证明几何快照不变）。"""
    out = {}
    for comp in scene.components:
        n_smooth = smooth_by_comp[comp.cid][0]
        tb = bases_by_comp[comp.cid]
        h = hashlib.sha256()
        for arr in (n_smooth, tb.T, tb.B, tb.Ntri, tb.det):
            h.update(array_content_hash(arr).encode())
        out[comp.cid] = h.hexdigest()
    return out
