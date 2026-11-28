"""列块编码与跳过索引的本地持久化、复用与完整性校验。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .config import layout_fingerprint
from .errors import (
    KernelError,
    ERR_INDEX_CORRUPT,
    ERR_MANIFEST_CORRUPT,
    ERR_STORE_FINGERPRINT_MISMATCH,
    ERR_STORE_NOT_FOUND,
)
from .model import COLUMN_ORDER
from .skipindex import entry_checksum, verify_index_entries
from .tablet import describe_block

MANIFEST_NAME = "manifest.json"
DATA_NAME = "blocks.bin"


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def save_store(
    store_dir: str | Path,
    cfg: dict[str, Any],
    profile: str,
    granularity: int,
    blocks: list,
    encoded_blocks: list[dict[str, dict[str, Any]]],
    index_entries: list[dict[str, Any]],
    encoding_summary: dict[str, Any],
) -> dict[str, Any]:
    directory = Path(store_dir)
    directory.mkdir(parents=True, exist_ok=True)
    data_path = directory / DATA_NAME
    block_meta: list[dict[str, Any]] = []
    with data_path.open("wb") as handle:
        for block, encoded in zip(blocks, encoded_blocks):
            columns_meta = {}
            for column in COLUMN_ORDER:
                item = encoded[column]
                offset = handle.tell()
                blob = item["blob"]
                handle.write(blob)
                columns_meta[column] = {
                    "codec": item["codec"],
                    "reason": item["reason"],
                    "stats": item["stats"],
                    "raw_bytes": item["raw_bytes"],
                    "encoded_bytes": item["encoded_bytes"],
                    "ratio": item["ratio"],
                    "offset": offset,
                    "length": len(blob),
                    "checksum": hashlib.sha256(blob).hexdigest(),
                }
            block_meta.append({
                **describe_block(block),
                "columns": columns_meta,
            })
    data_checksum = _sha256_file(data_path)

    serializable_index = json.loads(json.dumps(index_entries))
    manifest = {
        "schema_version": 1,
        "fingerprint": layout_fingerprint(cfg, profile, granularity),
        "profile": profile,
        "granularity": int(granularity),
        "block_count": len(blocks),
        "blocks": block_meta,
        "skip_index": serializable_index,
        "encoding_summary": encoding_summary,
        "data_file": DATA_NAME,
        "data_checksum": data_checksum,
    }
    manifest["manifest_checksum"] = hashlib.sha256(
        json.dumps(
            {k: v for k, v in manifest.items() if k != "manifest_checksum"},
            sort_keys=True,
            ensure_ascii=False,
        ).encode("utf-8")
    ).hexdigest()
    (directory / MANIFEST_NAME).write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return {
        "store_dir": str(directory),
        "data_file": str(data_path),
        "data_checksum": data_checksum,
        "block_count": len(blocks),
        "index_entry_count": len(index_entries),
    }


def load_manifest(store_dir: str | Path) -> dict[str, Any]:
    directory = Path(store_dir)
    manifest_path = directory / MANIFEST_NAME
    if not manifest_path.exists():
        raise KernelError(ERR_STORE_NOT_FOUND, f"清单缺失: {manifest_path}")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise KernelError(ERR_MANIFEST_CORRUPT, str(exc)) from exc
    stored_checksum = manifest.get("manifest_checksum")
    actual = hashlib.sha256(
        json.dumps(
            {k: v for k, v in manifest.items() if k != "manifest_checksum"},
            sort_keys=True,
            ensure_ascii=False,
        ).encode("utf-8")
    ).hexdigest()
    if stored_checksum != actual:
        raise KernelError(ERR_MANIFEST_CORRUPT, f"{manifest_path} 清单校验和不匹配")
    return manifest


def load_store(
    store_dir: str | Path, cfg: dict[str, Any]
) -> tuple[dict[str, Any], bytes]:
    """加载并校验持久化产物；指纹不符直接拒绝复用。"""
    directory = Path(store_dir)
    manifest = load_manifest(directory)
    expected_fp = layout_fingerprint(
        cfg, manifest["profile"], int(manifest["granularity"])
    )
    if manifest.get("fingerprint") != expected_fp:
        raise KernelError(ERR_STORE_FINGERPRINT_MISMATCH)

    data_path = directory / manifest["data_file"]
    if not data_path.exists():
        raise KernelError(ERR_STORE_NOT_FOUND, f"数据文件缺失: {data_path}")
    data_blob = data_path.read_bytes()
    if hashlib.sha256(data_blob).hexdigest() != manifest["data_checksum"]:
        raise KernelError(ERR_MANIFEST_CORRUPT, f"{data_path} 数据文件校验和不匹配")

    for block in manifest["blocks"]:
        for column, meta in block["columns"].items():
            chunk = data_blob[meta["offset"]:meta["offset"] + meta["length"]]
            if hashlib.sha256(chunk).hexdigest() != meta["checksum"]:
                raise KernelError(
                    ERR_MANIFEST_CORRUPT,
                    f"列块 {block['block_id']} 列 {column} 编码字节损坏",
                )
    verify_index_entries(manifest["skip_index"])
    return manifest, data_blob


def hydrate_encoded_blocks(
    manifest: dict[str, Any], data_blob: bytes
) -> list[dict[str, dict[str, Any]]]:
    """把持久化字节还原为查询引擎需要的 encoded_blocks 结构。"""
    hydrated: list[dict[str, dict[str, Any]]] = []
    for block in manifest["blocks"]:
        columns: dict[str, dict[str, Any]] = {}
        for column in COLUMN_ORDER:
            meta = block["columns"][column]
            blob = data_blob[meta["offset"]:meta["offset"] + meta["length"]]
            columns[column] = {
                "codec": meta["codec"],
                "reason": meta["reason"],
                "stats": meta["stats"],
                "raw_bytes": meta["raw_bytes"],
                "encoded_bytes": meta["encoded_bytes"],
                "ratio": meta["ratio"],
                "blob": blob,
            }
        hydrated.append(columns)
    return hydrated


def reencode_index_for_verification(
    entries: list[dict[str, Any]], rebuilt_entries: list[dict[str, Any]]
) -> None:
    if len(entries) != len(rebuilt_entries):
        raise KernelError(ERR_INDEX_CORRUPT, "索引条目数量与列块不符")
    for stored, rebuilt in zip(entries, rebuilt_entries):
        if stored.get("checksum") != entry_checksum(stored):
            raise KernelError(ERR_INDEX_CORRUPT, f"{stored.get('entry_id')} 自校验失败")
        if stored["checksum"] != rebuilt["checksum"]:
            raise KernelError(
                ERR_INDEX_CORRUPT,
                f"{stored.get('entry_id')} 与重建索引内容不符",
            )


def manifest_public_view(manifest: dict[str, Any]) -> dict[str, Any]:
    """清单对外视图：编码字节以 base64 摘要形式展示，控制输出体积。"""
    view = json.loads(json.dumps(manifest))
    for block in view["blocks"]:
        for column in block["columns"].values():
            column.pop("offset", None)
    return view
