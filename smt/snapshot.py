"""可持久化训练快照与版本校验。

快照为单个确定性 JSON 文件，内容包括：
  - schema_version / table_version / lm_version（语义化整数版本）；
  - 平行语料、对齐文件、单语语料的 SHA-256 指纹；
  - 短语表聚合记录与每句原始抽取缓存（增量更新所需）；
  - 语言模型全部 n-gram 计数、词表与 OOV 规则。

解码前重新计算当前语料指纹并与快照比对：任一不一致即判定快照过期，
默认拒绝解码（E4002），避免语料增补后误用旧短语表。
"""

import hashlib
import json
from dataclasses import dataclass

from .errors import E_SNAPSHOT_CORRUPT, E_SNAPSHOT_STALE, ErrorCollector
from .langmodel import LanguageModel
from .phrasetable import ExtractionConfig, PhraseTable

SCHEMA_VERSION = 1


def file_fingerprint(path: str) -> str:
    """对文件原始字节计算 SHA-256，保证换行/空白变化也能被识别。"""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass
class Fingerprints:
    parallel: str
    alignment: str
    mono: str

    def to_dict(self) -> dict:
        return {
            "parallel": self.parallel,
            "alignment": self.alignment,
            "mono": self.mono,
        }


def compute_fingerprints(parallel_path: str, alignment_path: str, mono_path: str) -> Fingerprints:
    return Fingerprints(
        parallel=file_fingerprint(parallel_path),
        alignment=file_fingerprint(alignment_path),
        mono=file_fingerprint(mono_path),
    )


def build_snapshot_dict(
    table: PhraseTable,
    model: LanguageModel,
    fingerprints: Fingerprints,
    *,
    table_version: int,
    lm_version: int,
) -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "table_version": table_version,
        "lm_version": lm_version,
        "fingerprints": fingerprints.to_dict(),
        "extraction_config": {
            "max_phrase_len": table.config.max_phrase_len,
            "max_length_ratio": table.config.max_length_ratio,
            "min_alignment_coverage": table.config.min_alignment_coverage,
        },
        "phrase_table": {
            "size": table.size(),
            "records": table.to_records(),
            "raw_by_sid": table.raw_to_jsonable(),
        },
        "language_model": model.to_dict(),
    }


def save_snapshot(path: str, payload: dict) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, sort_keys=True, indent=2)
        handle.write("\n")


def load_snapshot(path: str, errors: ErrorCollector) -> dict | None:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except FileNotFoundError:
        errors.add(E_SNAPSHOT_CORRUPT, f"快照文件不存在: {path}")
        return None
    except (json.JSONDecodeError, OSError) as exc:
        errors.add(E_SNAPSHOT_CORRUPT, f"快照文件损坏，无法解析: {exc}")
        return None
    required = {"schema_version", "table_version", "lm_version", "fingerprints",
                "phrase_table", "language_model"}
    if not required.issubset(payload):
        errors.add(
            E_SNAPSHOT_CORRUPT,
            f"快照缺少必要字段: {sorted(required - set(payload))}",
        )
        return None
    if payload["schema_version"] != SCHEMA_VERSION:
        errors.add(
            E_SNAPSHOT_CORRUPT,
            (
                f"快照 schema 版本 {payload['schema_version']} 与当前 "
                f"{SCHEMA_VERSION} 不兼容"
            ),
        )
        return None
    return payload


def check_freshness(
    payload: dict, current: Fingerprints, errors: ErrorCollector
) -> bool:
    """指纹一致返回 True；任一不一致记录 E4002 并返回 False。"""
    stored = payload["fingerprints"]
    mismatches = [
        name
        for name in ("parallel", "alignment", "mono")
        if stored.get(name) != getattr(current, name)
    ]
    if mismatches:
        errors.add(
            E_SNAPSHOT_STALE,
            (
                "快照已过期：以下语料指纹与当前文件不一致 "
                f"{mismatches}；请重新运行 train/update 生成新快照"
            ),
        )
        return False
    return True


def table_from_snapshot(payload: dict) -> PhraseTable:
    """从快照恢复短语表（聚合记录与每句原始缓存同时还原）。"""
    cfg = payload["extraction_config"]
    table = PhraseTable(
        ExtractionConfig(
            max_phrase_len=int(cfg["max_phrase_len"]),
            max_length_ratio=float(cfg["max_length_ratio"]),
            min_alignment_coverage=float(cfg["min_alignment_coverage"]),
        )
    )
    from .phrasetable import PhraseEntry, RawPhrase

    for sid_text, raws in payload["phrase_table"]["raw_by_sid"].items():
        table.raw_by_sid[int(sid_text)] = [
            RawPhrase(
                sid=int(sid_text),
                source=tuple(item["source"]),
                target=tuple(item["target"]),
                src_span=tuple(item["src_span"]),
                tgt_span=tuple(item["tgt_span"]),
                edges=tuple(tuple(edge) for edge in item["edges"]),
            )
            for item in raws
        ]
    for record in payload["phrase_table"]["records"]:
        source = tuple(record["source"])
        target = tuple(record["target"])
        table.entries[(source, target)] = PhraseEntry(
            source=source,
            target=target,
            count=int(record["count"]),
            probability=float(record["probability"]),
            sids=list(record["sids"]),
            edges=[tuple(edge) for edge in record["edges"]],
        )
    return table


def model_from_snapshot(payload: dict, errors: ErrorCollector) -> LanguageModel | None:
    return LanguageModel.from_dict(payload["language_model"], errors)
