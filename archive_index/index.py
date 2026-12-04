"""倒排压缩索引：压缩块层 + 块级跳跃表（业务要求 2、3）。

落盘布局（全部为本地文件）::

    index_dir/
      index_manifest.json     # 构建信息 + 每个主题词的压缩帧目录（压缩层）
      block_accounting.csv    # 逐块核算表（偏移/压缩字节/原始字节/最大文档号）
      byte_accounting.json    # NumPy 批量核算结果
      blobs/term_00000.bin    # 各主题词压缩帧拼接（按帧目录偏移切片）
      jump/term_00000.json    # 各主题词块级跳跃表（独立第二视图）

跳跃表与压缩帧目录是两份独立落盘视图；``validate_structure`` 交叉核对
块序号连续性、偏移前缀和、偏移/长度/最大文档号一致性与 blob 边界，
任何不符都抛 ``IndexCorruptionError``（业务码 E_INDEX）。
"""

from __future__ import annotations

import csv
import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from . import accounting as acct
from .catalog import Catalog
from .codec import CODEC_NAME, build_block_payload, decode_block_frame
from .errors import BlockDecodeError, IndexCorruptionError

MANIFEST_NAME = "index_manifest.json"
ACCOUNTING_CSV_NAME = "block_accounting.csv"
BYTE_ACCOUNTING_NAME = "byte_accounting.json"
BLOBS_DIR = "blobs"
JUMP_DIR = "jump"


@dataclass(frozen=True)
class BlockFrame:
    """压缩层帧目录条目。"""

    block_index: int
    block_id: str
    doc_min: int
    doc_max: int
    doc_count: int
    offset: int
    comp_bytes: int
    raw_bytes: int
    frame_crc32: str
    raw_crc32: str

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass(frozen=True)
class JumpEntry:
    """跳跃表条目（业务要求 3 的最小字段集）。"""

    block_index: int
    block_id: str
    doc_min: int
    doc_max: int
    offset: int
    comp_bytes: int

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass
class TermIndex:
    term: str
    term_id: str
    blob_name: str
    block_size: int
    frames: list[BlockFrame] = field(default_factory=list)
    jumps: list[JumpEntry] = field(default_factory=list)

    @property
    def frames_by_index(self) -> dict[int, BlockFrame]:
        return {frame.block_index: frame for frame in self.frames}

    @property
    def total_comp_bytes(self) -> int:
        return sum(frame.comp_bytes for frame in self.frames)

    @property
    def total_raw_bytes(self) -> int:
        return sum(frame.raw_bytes for frame in self.frames)


@dataclass
class BuildReport:
    index_dir: str
    term_count: int
    block_count: int
    comp_total_bytes: int
    raw_total_bytes: int
    accounting_csv: str
    manifest: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "index_dir": self.index_dir,
            "term_count": self.term_count,
            "block_count": self.block_count,
            "comp_total_bytes": self.comp_total_bytes,
            "raw_total_bytes": self.raw_total_bytes,
            "accounting_csv": self.accounting_csv,
        }


def _write_json(path: Path, payload: Any) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False), encoding="utf-8")


def build_index(
    catalog: Catalog,
    index_dir: str | Path,
    *,
    block_size: int = 32,
    overwrite: bool = True,
) -> BuildReport:
    """把 Catalog 的主题词倒排序列构建为压缩块索引 + 跳跃表。"""
    if block_size <= 0:
        raise ValueError("block_size 必须为正整数")
    index_path = Path(index_dir)
    if index_path.exists() and overwrite:
        shutil.rmtree(index_path)
    (index_path / BLOBS_DIR).mkdir(parents=True, exist_ok=True)
    (index_path / JUMP_DIR).mkdir(parents=True, exist_ok=True)

    manifest_terms: list[dict[str, Any]] = []
    accounting_rows: list[list[Any]] = []
    total_blocks = 0
    total_comp = 0
    total_raw = 0

    for seq, term in enumerate(catalog.term_names):
        term_id = f"term_{seq:05d}"
        docs = catalog.postings[term]
        blob = bytearray()
        frames: list[dict[str, Any]] = []
        jumps: list[dict[str, Any]] = []
        offset = 0

        for block_index, start in enumerate(range(0, len(docs), block_size)):
            chunk = docs[start : start + block_size]
            payload = build_block_payload(chunk)
            block_id = f"{term_id}:b{block_index:05d}"
            frame_entry = {
                "block_index": block_index,
                "block_id": block_id,
                "doc_min": chunk[0],
                "doc_max": chunk[-1],
                "doc_count": len(chunk),
                "offset": offset,
                "comp_bytes": payload.comp_bytes,
                "raw_bytes": payload.raw_bytes,
                "frame_crc32": payload.frame_crc32,
                "raw_crc32": payload.raw_crc32,
            }
            jump_entry = {
                "block_index": block_index,
                "block_id": block_id,
                "doc_min": chunk[0],
                "doc_max": chunk[-1],
                "offset": offset,
                "comp_bytes": payload.comp_bytes,
            }
            frames.append(frame_entry)
            jumps.append(jump_entry)
            accounting_rows.append(
                [
                    term_id,
                    term,
                    block_index,
                    block_id,
                    chunk[0],
                    chunk[-1],
                    len(chunk),
                    offset,
                    payload.comp_bytes,
                    payload.raw_bytes,
                    payload.frame_crc32,
                    payload.raw_crc32,
                ]
            )
            blob.extend(payload.frame)
            offset += payload.comp_bytes
            total_blocks += 1
            total_comp += payload.comp_bytes
            total_raw += payload.raw_bytes

        blob_name = f"{term_id}.bin"
        (index_path / BLOBS_DIR / blob_name).write_bytes(bytes(blob))
        _write_json(
            index_path / JUMP_DIR / f"{term_id}.json",
            {
                "format": "archive-jump/1",
                "term": term,
                "term_id": term_id,
                "block_size": block_size,
                "block_count": len(jumps),
                "blocks": jumps,
            },
        )
        manifest_terms.append(
            {
                "term": term,
                "term_id": term_id,
                "blob": f"{BLOBS_DIR}/{blob_name}",
                "jump_table": f"{JUMP_DIR}/{term_id}.json",
                "block_size": block_size,
                "term_frequency": catalog.term_stats[term].term_frequency,
                "list_length": len(docs),
                "block_count": len(frames),
                "comp_total_bytes": offset,
                "raw_total_bytes": sum(frame["raw_bytes"] for frame in frames),
                "frames": frames,
            }
        )

    totals = {
        "term_count": len(manifest_terms),
        "block_count": total_blocks,
        "comp_total_bytes": total_comp,
        "raw_total_bytes": total_raw,
    }
    manifest = {
        "format": "archive-index/1",
        "codec": CODEC_NAME,
        "accounting": "numpy-cumsum-offset-reconcile",
        "block_size": block_size,
        "source_catalog": catalog.path,
        "catalog_sha256": catalog.sha256,
        "catalog_valid_records": len(catalog.valid_records),
        "catalog_invalid_entries": len(catalog.invalid),
        "totals": totals,
        "terms": manifest_terms,
    }
    _write_json(index_path / MANIFEST_NAME, manifest)

    csv_path = index_path / ACCOUNTING_CSV_NAME
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "term_id",
                "term",
                "block_index",
                "block_id",
                "doc_min",
                "doc_max",
                "doc_count",
                "offset",
                "comp_bytes",
                "raw_bytes",
                "frame_crc32",
                "raw_crc32",
            ]
        )
        writer.writerows(accounting_rows)

    # NumPy 批量核算：逐词表重建偏移并汇总字节，落盘审计。
    byte_accounting: dict[str, Any] = {"terms": []}
    for term_entry in manifest_terms:
        reconciliation = acct.reconcile_offsets(term_entry["frames"])
        byte_accounting["terms"].append(
            {
                "term": term_entry["term"],
                "term_id": term_entry["term_id"],
                "reconcile_ok": reconciliation["ok"],
                "mismatches": reconciliation["mismatches"],
                "comp_total": reconciliation["comp_total"],
                "raw_total": term_entry["raw_total_bytes"],
                "block_count": reconciliation["block_count"],
            }
        )
    _write_json(index_path / BYTE_ACCOUNTING_NAME, byte_accounting)

    return BuildReport(
        index_dir=str(index_path),
        term_count=len(manifest_terms),
        block_count=total_blocks,
        comp_total_bytes=total_comp,
        raw_total_bytes=total_raw,
        accounting_csv=str(csv_path),
        manifest=manifest,
    )


def load_index(index_dir: str | Path) -> IndexStore:
    """加载索引目录为 IndexStore（只读取清单与跳跃表，blob 按需读取）。"""
    index_path = Path(index_dir)
    manifest_path = index_path / MANIFEST_NAME
    if not manifest_path.is_file():
        raise IndexCorruptionError(
            f"索引清单不存在: {manifest_path}",
            details={"index_dir": str(index_path)},
        )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    store = IndexStore(index_dir=index_path, manifest=manifest)
    for term_entry in manifest.get("terms", []):
        term = term_entry["term"]
        jump_path = index_path / term_entry["jump_table"]
        if not jump_path.is_file():
            raise IndexCorruptionError(
                f"跳跃表文件缺失: {jump_path}",
                term=term,
            )
        jump_doc = json.loads(jump_path.read_text(encoding="utf-8"))
        frames = [BlockFrame(**frame) for frame in term_entry["frames"]]
        jumps = [JumpEntry(**block) for block in jump_doc["blocks"]]
        store.terms[term] = TermIndex(
            term=term,
            term_id=term_entry["term_id"],
            blob_name=term_entry["blob"],
            block_size=int(manifest.get("block_size", 32)),
            frames=frames,
            jumps=jumps,
        )
    return store


@dataclass
class IndexStore:
    index_dir: Path
    manifest: dict[str, Any]
    terms: dict[str, TermIndex] = field(default_factory=dict)
    _handles: dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def block_size(self) -> int:
        return int(self.manifest.get("block_size", 32))

    def blob_path(self, term_index: TermIndex) -> Path:
        return self.index_dir / term_index.blob_name

    def open_blob(self, term_index: TermIndex):
        key = term_index.blob_name
        if key not in self._handles:
            self._handles[key] = self.blob_path(term_index).open("rb")
        return self._handles[key]

    def close(self) -> None:
        for handle in self._handles.values():
            try:
                handle.close()
            except Exception:
                pass
        self._handles.clear()

    def __enter__(self) -> "IndexStore":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def read_frame(self, term_index: TermIndex, frame: BlockFrame) -> bytes:
        handle = self.open_blob(term_index)
        handle.seek(frame.offset)
        data = handle.read(frame.comp_bytes)
        if len(data) != frame.comp_bytes:
            raise BlockDecodeError(
                "读取压缩帧字节数不足（blob 被截断）",
                term=term_index.term,
                block_index=frame.block_index,
                details={"expected": frame.comp_bytes, "actual": len(data)},
            )
        return data


def validate_structure(store: IndexStore) -> list[dict[str, Any]]:
    """交叉校验压缩层与跳跃表层的严格一致性；发现损坏抛 E_INDEX。"""
    issues: list[dict[str, Any]] = []
    for term, term_index in store.terms.items():
        frames = term_index.frames
        jumps = term_index.jumps
        blob_path = store.blob_path(term_index)

        if not blob_path.is_file():
            issues.append({"term": term, "kind": "blob_missing", "path": str(blob_path)})
            continue
        blob_size = blob_path.stat().st_size

        if len(frames) != len(jumps):
            issues.append(
                {
                    "term": term,
                    "kind": "block_count_mismatch",
                    "frame_count": len(frames),
                    "jump_count": len(jumps),
                }
            )

        reconciliation = acct.reconcile_offsets([frame.to_dict() for frame in frames])
        if not reconciliation["ok"]:
            for mismatch in reconciliation["mismatches"]:
                issues.append({"term": term, "kind": "frame_offset", **mismatch})

        for problem in acct.check_blob_bounds([frame.to_dict() for frame in frames], blob_size):
            issues.append({"term": term, "kind": "frame_out_of_blob_bounds", **problem})

        for position, jump in enumerate(jumps):
            if jump.block_index != position:
                issues.append(
                    {
                        "term": term,
                        "kind": "jump_block_index",
                        "position": position,
                        "stored_block_index": jump.block_index,
                    }
                )
            frame = term_index.frames_by_index.get(jump.block_index)
            if frame is None:
                issues.append(
                    {
                        "term": term,
                        "kind": "jump_without_frame",
                        "block_index": jump.block_index,
                        "block_id": jump.block_id,
                    }
                )
                continue
            if jump.block_id != frame.block_id:
                issues.append(
                    {
                        "term": term,
                        "kind": "block_id_mismatch",
                        "block_index": jump.block_index,
                        "jump_block_id": jump.block_id,
                        "frame_block_id": frame.block_id,
                    }
                )
            if jump.offset != frame.offset:
                issues.append(
                    {
                        "term": term,
                        "kind": "offset_mismatch",
                        "block_index": jump.block_index,
                        "jump_offset": jump.offset,
                        "frame_offset": frame.offset,
                    }
                )
            if jump.comp_bytes != frame.comp_bytes:
                issues.append(
                    {
                        "term": term,
                        "kind": "comp_bytes_mismatch",
                        "block_index": jump.block_index,
                        "jump_comp_bytes": jump.comp_bytes,
                        "frame_comp_bytes": frame.comp_bytes,
                    }
                )
            if jump.doc_min != frame.doc_min or jump.doc_max != frame.doc_max:
                issues.append(
                    {
                        "term": term,
                        "kind": "doc_bounds_mismatch",
                        "block_index": jump.block_index,
                        "jump": [jump.doc_min, jump.doc_max],
                        "frame": [frame.doc_min, frame.doc_max],
                    }
                )
            if jump.doc_min > jump.doc_max:
                issues.append(
                    {
                        "term": term,
                        "kind": "invalid_doc_range",
                        "block_index": jump.block_index,
                        "doc_min": jump.doc_min,
                        "doc_max": jump.doc_max,
                    }
                )

    if issues:
        first = issues[0]
        raise IndexCorruptionError(
            f"跳跃表与压缩块层不一致，共 {len(issues)} 处损坏；首处: {first.get('kind')} "
            f"term={first.get('term')} block={first.get('block_index')}",
            term=first.get("term"),
            block_index=first.get("block_index"),
            details={"issues": issues, "issue_count": len(issues)},
        )
    return issues


@dataclass
class DeepBlockCheck:
    term: str
    block_index: int
    block_id: str
    ok: bool
    error: str | None = None
    decoded_min: int | None = None
    decoded_max: int | None = None


def decode_all_blocks(store: IndexStore) -> list[DeepBlockCheck]:
    """逐块解压全部帧并核对 CRC 与文档号边界（深度校验 / 诊断用）。"""
    checks: list[DeepBlockCheck] = []
    for term, term_index in store.terms.items():
        for frame in term_index.frames:
            check = DeepBlockCheck(
                term=term,
                block_index=frame.block_index,
                block_id=frame.block_id,
                ok=True,
                decoded_min=frame.doc_min,
                decoded_max=frame.doc_max,
            )
            try:
                decoded = decode_block_frame(
                    store.read_frame(term_index, frame),
                    expected_count=frame.doc_count,
                    expected_raw_crc=frame.raw_crc32,
                    expected_frame_crc=frame.frame_crc32,
                )
                check.decoded_min = decoded.docs[0]
                check.decoded_max = decoded.docs[-1]
                if decoded.docs[0] != frame.doc_min or decoded.docs[-1] != frame.doc_max:
                    check.ok = False
                    check.error = (
                        f"解码边界与帧目录不符: decoded=[{decoded.docs[0]},{decoded.docs[-1]}] "
                        f"manifest=[{frame.doc_min},{frame.doc_max}]"
                    )
            except BlockDecodeError as exc:
                check.ok = False
                check.error = str(exc)
            checks.append(check)
    return checks


def validate_index(store: IndexStore, *, deep: bool = False) -> dict[str, Any]:
    """索引健康校验入口；结构不一致抛 E_INDEX，深度解码问题汇总返回。"""
    validate_structure(store)
    result: dict[str, Any] = {"code": "OK", "structure_ok": True, "deep": deep, "decode_failures": []}
    if deep:
        checks = decode_all_blocks(store)
        failures = [
            {
                "term": check.term,
                "block_index": check.block_index,
                "block_id": check.block_id,
                "error": check.error,
                "decoded_min": check.decoded_min,
                "decoded_max": check.decoded_max,
            }
            for check in checks
            if not check.ok
        ]
        result["decode_failures"] = failures
        result["deep_ok"] = not failures
        if failures:
            result["code"] = "E_DECODE"
    return result


def copy_index(src: str | Path, dst: str | Path) -> Path:
    """复制索引目录（损坏注入演练在副本上进行，保护正式索引）。"""
    src_path = Path(src)
    dst_path = Path(dst)
    if dst_path.exists():
        shutil.rmtree(dst_path)
    shutil.copytree(src_path, dst_path)
    return dst_path


def numpy_offset_report(blocks: list[dict[str, Any]]) -> dict[str, Any]:
    """对外暴露的 NumPy 批量核算便捷函数。"""
    return acct.reconcile_offsets(blocks)


# 让 numpy 在模块层面被显式使用（批量核算数组由 accounting 模块构造，
# 这里保留导入以便环境审计与后续向量化扩展）。
_ = np
