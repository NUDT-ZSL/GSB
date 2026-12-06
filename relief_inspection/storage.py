"""Local persistence of inspection records with format versioning."""

import json
import os

import numpy as np

from .common import FORMAT_VERSION, VersionError, to_native


def record_dir(store_dir, artwork_id, batch_id):
    return os.path.join(store_dir, artwork_id, batch_id)


def save_record(store_dir, record, arrays=None):
    """Persist one inspection record (JSON + optional npy arrays)."""
    out_dir = record_dir(store_dir, record["artwork_id"], record["batch_id"])
    os.makedirs(out_dir, exist_ok=True)
    photo_id = record["photo_id"]
    record = dict(record)
    record["format_version"] = FORMAT_VERSION
    if arrays:
        files = {}
        for name, arr in arrays.items():
            fname = f"{photo_id}_{name}.npy"
            np.save(os.path.join(out_dir, fname), arr)
            files[name] = fname
        record.setdefault("arrays", {}).update(files)
    path = os.path.join(out_dir, f"{photo_id}.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(to_native(record), fh, sort_keys=True, indent=2)
        fh.write("\n")
    return path


def load_record(path):
    """Load a record, refusing incompatible format versions."""
    with open(path, "r", encoding="utf-8") as fh:
        record = json.load(fh)
    version = record.get("format_version")
    if version != FORMAT_VERSION:
        raise VersionError(
            f"record {path} has format_version={version}, supported={FORMAT_VERSION}"
        )
    return record


def iter_records(store_dir, artwork_id=None, batch_id=None):
    """Yield (path, record) for all stored records matching the filters."""
    if not os.path.isdir(store_dir):
        return
    for artwork in sorted(os.listdir(store_dir)):
        if artwork_id and artwork != artwork_id:
            continue
        a_dir = os.path.join(store_dir, artwork)
        if not os.path.isdir(a_dir):
            continue
        for batch in sorted(os.listdir(a_dir)):
            if batch_id and batch != batch_id:
                continue
            b_dir = os.path.join(a_dir, batch)
            if not os.path.isdir(b_dir):
                continue
            for fname in sorted(os.listdir(b_dir)):
                if fname.endswith(".json"):
                    path = os.path.join(b_dir, fname)
                    yield path, load_record(path)


def query(store_dir, artwork_id=None, batch_id=None, keypoint_id=None):
    """Query history by artwork / batch / keypoint."""
    rows = []
    for path, record in iter_records(store_dir, artwork_id, batch_id):
        entry = {
            "path": path,
            "artwork_id": record.get("artwork_id"),
            "batch_id": record.get("batch_id"),
            "photo_id": record.get("photo_id"),
            "status": record.get("status"),
            "scale_factor": record.get("scale", {}).get("factor"),
            "usable_for_repair": record.get("usable_for_repair"),
        }
        if keypoint_id is not None:
            matches = [
                kp for kp in record.get("keypoints", []) if kp.get("id") == keypoint_id
            ]
            rejected = record.get("rejected_keypoints", {})
            entry["keypoint_measurements"] = matches
            if keypoint_id in rejected:
                entry["keypoint_rejection"] = rejected[keypoint_id]
            if not matches and keypoint_id not in rejected:
                continue
        rows.append(entry)
    return rows
