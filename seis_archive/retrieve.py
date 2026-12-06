"""区间回取内核。

流程：起止时刻 -> 采样序号 -> 索引二分定位首末块 -> 块内偏移/条数表 ->
仅解码命中块 -> 摘要核验 -> 按序号拼接（先写入块优先）->
重叠裁决 / 缺口标记 / 损坏块隔离与邻块补齐 -> 片段、来源区间与解码账目。
"""
from __future__ import annotations
import io
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from . import paths
from .archive import ArchiveManifest, BlockInfo, decode_block_from_disk, load_archive_manifest
from .index import build_offset_plan
from .ledger import Ledger
from .loader import load_sample
from .model import (
    QueryRequest,
    dump_json,
    load_json,
    sample_index_to_time,
    time_to_sample_index,
)


@dataclass
class RetrievalOutcome:
    result: dict[str, Any]
    indices: np.ndarray
    values: np.ndarray
    valid: np.ndarray
    repaired: np.ndarray


def load_record_meta(sample_dir: Path | str) -> dict[tuple[str, str], dict[str, Any]]:
    """读取每通道的起始时刻/采样率/样本数。

    只采用装载校验通过的记录，避免样本中故意构造的冲突/坏记录覆盖正确基准。
    """
    bundle = load_sample(sample_dir)
    meta: dict[tuple[str, str], dict[str, Any]] = {}
    for record in bundle.records:
        meta[(record.station, record.channel)] = {
            "start_time": record.start_time,
            "sample_rate_hz": record.sample_rate_hz,
            "n_samples": record.n_samples,
            "record_id": record.record_id,
        }
    return meta


def _fragment_digest(values: np.ndarray, valid: np.ndarray) -> str:
    import hashlib

    return hashlib.sha256(
        np.asarray(values, dtype="<i4").tobytes() + b"#" + np.asarray(valid, dtype=np.uint8).tobytes()
    ).hexdigest()


def save_npz_deterministic(path: Path | str, **arrays: np.ndarray) -> None:
    """写内容确定性的 NPZ（固定 ZIP 时间戳），便于反复运行时逐字节比对产物。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, array in arrays.items():
            buffer = io.BytesIO()
            np.lib.format.write_array(buffer, np.asarray(array), allow_pickle=False)
            info = zipfile.ZipInfo(f"{name}.npy", date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, buffer.getvalue())


def retrieve_query(
    query_raw: QueryRequest | dict[str, Any],
    manifest: ArchiveManifest,
    run_dir: Path | str,
    *,
    record_meta: dict[tuple[str, str], dict[str, Any]] | None = None,
    sample_dir: Path | str | None = None,
    baseline_account: dict[str, Any] | None = None,
) -> RetrievalOutcome:
    query = query_raw if isinstance(query_raw, QueryRequest) else QueryRequest.from_dict(query_raw)
    run_dir = Path(run_dir)

    if record_meta is None:
        if sample_dir is not None:
            record_meta = load_record_meta(sample_dir)
        else:
            report = load_json(paths.reports_dir(run_dir) / paths.LOAD_REPORT_NAME)
            record_meta = {
                (ch["station"], ch["channel"]): {
                    "start_time": ch["start_time"],
                    "sample_rate_hz": ch["sample_rate_hz"],
                    "n_samples": ch["n_samples"],
                }
                for ch in report["block_index_preview"]["channels"]
            }
    meta = record_meta.get((query.station, query.channel))
    if meta is None:
        raise KeyError(f"回取查询引用了未知台站通道: {query.station}/{query.channel}")

    idx_start = time_to_sample_index(meta["start_time"], query.start_time, meta["sample_rate_hz"])
    idx_end = time_to_sample_index(meta["start_time"], query.end_time, meta["sample_rate_hz"])
    if idx_end <= idx_start:
        raise ValueError(f"查询窗口为空或起止颠倒: {query.query_id} [{idx_start},{idx_end})")
    n_total = meta.get("n_samples")
    if isinstance(n_total, int) and (idx_start < 0 or idx_end > n_total):
        raise ValueError(
            f"查询窗口超出记录范围: {query.query_id} [{idx_start},{idx_end}) vs 0..{n_total}"
        )

    index = manifest.index_for(query.station, query.channel)
    hits = index.hit_blocks(idx_start, idx_end)
    plans = {block.block_id: build_offset_plan(block, idx_start, idx_end) for block in hits}
    plans = {bid: plan for bid, plan in plans.items() if plan is not None}
    hit_order_map = {block.block_id: order for order, block in enumerate(hits)}

    # ---- 仅解码命中块（窗口外块不会被读取）----
    outcomes: dict[str, dict[str, Any]] = {}
    for block in hits:
        _, samples, verification = decode_block_from_disk(run_dir, block)
        outcomes[block.block_id] = {"samples": samples, "verification": verification}

    nwin = idx_end - idx_start
    values = np.zeros(nwin, dtype=np.int32)
    valid_mask = np.zeros(nwin, dtype=bool)
    repaired_mask = np.zeros(nwin, dtype=bool)
    nominal_order = np.full(nwin, -1, dtype=np.int32)
    chosen_order = np.full(nwin, -1, dtype=np.int32)
    source_offset = np.full(nwin, -1, dtype=np.int64)
    coverage = np.zeros(nwin, dtype=np.int16)

    # 几何首写入者（不论摘要是否通过），用于重叠取舍裁决
    for order, block in enumerate(hits):
        plan = plans[block.block_id]
        lo_l = plan.window_lo - idx_start
        hi_l = plan.window_hi - idx_start
        coverage[lo_l:hi_l] += 1
        seg_nom = nominal_order[lo_l:hi_l]
        seg_nom[seg_nom == -1] = order

    # 可信块按写入顺序优先写入未分配位置（先写入块的采样值取舍）
    repair_usage: dict[str, int] = {}
    for order, block in enumerate(hits):
        oc = outcomes[block.block_id]
        verification = oc["verification"]
        samples = oc["samples"]
        if verification["status"] != "ok" or samples is None:
            continue
        plan = plans[block.block_id]
        segment = samples[plan.offset_start : plan.offset_start + plan.decode_count]
        lo_l = plan.window_lo - idx_start
        hi_l = plan.window_hi - idx_start
        target = chosen_order[lo_l:hi_l] == -1
        local_positions = np.arange(lo_l, hi_l, dtype=np.int64)[target]
        if local_positions.size == 0:
            continue
        values[local_positions] = segment[target]
        chosen_order[local_positions] = order
        global_indices = idx_start + local_positions
        # 该采样在块内的真实偏移 = 全局序号 - 块起始序号
        source_offset[local_positions] = global_indices - plan.seq_start
        valid_mask[local_positions] = True

    # ---- 重叠裁决（事件扫描）----
    events: list[tuple[int, int, int, str]] = []
    for order, block in enumerate(hits):
        plan = plans[block.block_id]
        events.append((plan.window_lo, +1, order, block.block_id))
        events.append((plan.window_hi, -1, order, block.block_id))
    events.sort(key=lambda event: (event[0], -event[1]))

    overlap_records: list[dict[str, Any]] = []
    adjudications: list[dict[str, Any]] = []
    active: dict[int, str] = {}
    cursor = idx_start
    for coord, delta, order, block_id in events:
        if coord > cursor and len(active) >= 2:
            orders_sorted = sorted(active)
            winner_order = orders_sorted[0]
            winner_id = active[winner_order]
            loser_ids = [active[ord_] for ord_ in orders_sorted[1:]]
            discarded = []
            for loser_order in orders_sorted[1:]:
                loser_block = hits[loser_order]
                discarded.append(
                    {
                        "block_id": loser_block.block_id,
                        "offset_start": cursor - loser_block.seq_start,
                        "decode_count": coord - cursor,
                        "seq_start": cursor,
                        "seq_end": coord,
                    }
                )
            record = {
                "seq_start": cursor,
                "seq_end": coord,
                "winner_block_id": winner_id,
                "loser_block_ids": loser_ids,
                "discarded": discarded,
                "rule": "first_writer_wins",
                "detail": (
                    f"序号区间 [{cursor},{coord}) 被 {len(active)} 个相邻块覆盖；"
                    f"按归档写入顺序保留 {winner_id} 的采样，丢弃 {', '.join(loser_ids)} "
                    f"在该重叠区间的重复取值。"
                ),
            }
            overlap_records.append(record)
            adjudications.append(
                {
                    "kind": "overlap",
                    "seq_start": cursor,
                    "seq_end": coord,
                    "winner_block_id": winner_id,
                    "loser_block_ids": loser_ids,
                    "rule": "first_writer_wins",
                    "detail": record["detail"],
                }
            )
        if delta == +1:
            active[order] = block_id
        else:
            active.pop(order, None)
        cursor = coord

    # ---- 逐位置分类 + 来源区间分段 ----
    def gap_reason_for(order: int) -> str:
        if order < 0:
            return "窗口序号没有任何块覆盖"
        status = outcomes[hits[order].block_id]["verification"]["status"]
        return {
            "missing_file": "命中块文件缺失（块缺口）",
            "payload_corrupt": "命中块载荷摘要校验失败，解码内容已隔离",
            "content_corrupt": "命中块内容摘要校验失败，解码内容已隔离",
            "decode_error": "命中块解码失败，内容不可用",
            "ok": "首写入块未提供有效采样",
        }.get(status, f"块状态异常: {status}")

    kind_at: list[str] = []
    for pos in range(nwin):
        nom = int(nominal_order[pos])
        ch = int(chosen_order[pos])
        if ch < 0:
            kind_at.append("gap")
        elif ch == nom:
            kind_at.append("value")
        else:
            kind_at.append("repaired")
            repaired_mask[pos] = True
            source_id = hits[ch].block_id
            repair_usage[source_id] = repair_usage.get(source_id, 0) + 1

    provenance_intervals: list[dict[str, Any]] = []
    gap_records: list[dict[str, Any]] = []
    repair_records: list[dict[str, Any]] = []
    interval_order = 0
    pos = 0
    while pos < nwin:
        kind = kind_at[pos]
        global_start = idx_start + pos
        if kind == "gap":
            nom_order = int(nominal_order[pos])
            nominal_block = hits[nom_order] if nom_order >= 0 else None
            source_block_id = nominal_block.block_id if nominal_block else None
            reason = gap_reason_for(nom_order)
            start_offset = global_start - nominal_block.seq_start if nominal_block else None
            key = ("gap", source_block_id, reason)
        else:
            chosen_block = hits[int(chosen_order[pos])]
            source_block_id = chosen_block.block_id
            start_offset = int(source_offset[pos])
            key = (kind, source_block_id)

        end = pos + 1
        while end < nwin:
            if kind_at[end] != kind:
                break
            if kind == "gap":
                nom_order_end = int(nominal_order[end])
                nb_end = hits[nom_order_end] if nom_order_end >= 0 else None
                sid_end = nb_end.block_id if nb_end else None
                reason_end = gap_reason_for(nom_order_end)
                if ("gap", sid_end, reason_end) != key:
                    break
            elif (kind_at[end], hits[int(chosen_order[end])].block_id) != key:
                break
            end += 1

        global_end = idx_start + end
        if kind == "gap":
            end_offset = (global_end - nominal_block.seq_start) if nominal_block else None
            interval = {
                "interval_order": interval_order,
                "seq_start": global_start,
                "seq_end": global_end,
                "kind": "gap",
                "source_block_id": source_block_id,
                "source_offset_start": start_offset,
                "source_offset_end": end_offset,
                "valid": False,
                "note": reason,
            }
            gap_records.append(
                {
                    "seq_start": global_start,
                    "seq_end": global_end,
                    "block_id": source_block_id,
                    "offset_start": start_offset,
                    "reason": reason,
                }
            )
            adjudications.append(
                {
                    "kind": "gap",
                    "seq_start": global_start,
                    "seq_end": global_end,
                    "fault_block_id": source_block_id,
                    "rule": "retain_gap_marker",
                    "detail": f"[{global_start},{global_end}) 保留缺口标记，不以零值填补：{reason}",
                }
            )
        else:
            end_offset = int(source_offset[end - 1]) + 1
            interval = {
                "interval_order": interval_order,
                "seq_start": global_start,
                "seq_end": global_end,
                "kind": kind,
                "source_block_id": source_block_id,
                "source_offset_start": start_offset,
                "source_offset_end": end_offset,
                "valid": True,
                "note": (
                    "可信块直接解码并按先写入规则拼接"
                    if kind == "value"
                    else "原首写入块校验失败/缺失，由覆盖同一序号的可信相邻块补齐"
                ),
            }
            provenance_intervals.append(interval)
            if kind == "repaired":
                nominal_block = hits[int(nominal_order[pos])]
                repair_records.append(
                    {
                        "seq_start": global_start,
                        "seq_end": global_end,
                        "fault_block_id": nominal_block.block_id,
                        "source_block_id": source_block_id,
                        "source_offset_start": start_offset,
                        "source_offset_end": end_offset,
                        "sample_count": global_end - global_start,
                    }
                )
                adjudications.append(
                    {
                        "kind": "repair",
                        "seq_start": global_start,
                        "seq_end": global_end,
                        "fault_block_id": nominal_block.block_id,
                        "source_block_id": source_block_id,
                        "rule": "trusted_neighbor_cover",
                        "detail": (
                            f"[{global_start},{global_end}) 的首写入块 {nominal_block.block_id} "
                            f"摘要核验未通过，改用可信块 {source_block_id} 的同序号采样补齐，"
                            f"块内偏移 [{start_offset},{end_offset})。"
                        ),
                    }
                )
        if kind == "gap":
            provenance_intervals.append(interval)
        interval_order += 1
        pos = end

    # ---- 损坏块标记（每个命中且核验失败的块一条）----
    corruption_records: list[dict[str, Any]] = []
    for order, block in enumerate(hits):
        verification = outcomes[block.block_id]["verification"]
        if verification["status"] == "ok":
            continue
        plan = plans[block.block_id]
        record = {
            "block_id": block.block_id,
            "station": block.station,
            "channel": block.channel,
            "block_index": block.block_index,
            "digest_status": verification["status"],
            "reasons": verification["reasons"],
            "seq_start": plan.window_lo,
            "seq_end": plan.window_hi,
            "offset_start": plan.offset_start,
            "decode_count": plan.decode_count,
            "degradation": (
                "该块解码值不予采用；窗口内对应序号改由可信邻块补齐，"
                "无覆盖时保留缺口标记并列入不可信区间。"
            ),
        }
        corruption_records.append(record)
        adjudications.append(
            {
                "kind": "corruption",
                "seq_start": plan.window_lo,
                "seq_end": plan.window_hi,
                "fault_block_id": block.block_id,
                "rule": "digest_verification",
                "detail": f"{block.block_id} 状态 {verification['status']}：{'; '.join(verification['reasons'])}",
            }
        )

    # ---- 修复候选全索引扫描（计划外额外解码通道；本样本修复源均为命中块）----
    decoded_ids = set(outcomes)
    extra_blocks: list[BlockInfo] = []
    extra_bytes = 0
    for gap in gap_records:
        for candidate in index.covering_blocks((gap["seq_start"] + gap["seq_end"] - 1) // 2):
            if candidate.block_id in decoded_ids:
                continue
            _, _, verification = decode_block_from_disk(run_dir, candidate)
            decoded_ids.add(candidate.block_id)
            extra_blocks.append(candidate)
            extra_bytes += int(verification["payload_bytes_read"])

    # ---- 命中块账目行 ----
    hit_rows: list[dict[str, Any]] = []
    hit_compressed_bytes = 0
    hit_raw_bytes = 0
    planned_slice_bytes = 0
    blocks_read = 0
    blocks_missing = 0
    for order, block in enumerate(hits):
        plan = plans[block.block_id]
        verification = outcomes[block.block_id]["verification"]
        payload_bytes = int(verification["payload_bytes_read"])
        hit_compressed_bytes += payload_bytes
        hit_raw_bytes += block.raw_bytes
        planned_slice_bytes += plan.decode_count * 4
        if verification["status"] == "missing_file":
            blocks_missing += 1
        else:
            blocks_read += 1
        repair_samples = int(repair_usage.get(block.block_id, 0))
        hit_rows.append(
            {
                "hit_order": order,
                "block_id": block.block_id,
                "station": block.station,
                "channel": block.channel,
                "block_index": block.block_index,
                "seq_start": block.seq_start,
                "seq_end": block.seq_end,
                "offset_start": plan.offset_start,
                "decode_count": plan.decode_count,
                "window_seq_start": plan.window_lo,
                "window_seq_end": plan.window_hi,
                "codec": block.codec,
                "width": block.width,
                "raw_bytes": block.raw_bytes,
                "payload_bytes": payload_bytes,
                "archive_payload_bytes": block.encoded_bytes,
                "candidate_bytes": block.candidate_bytes,
                "used_for_repair": repair_samples > 0,
                "repair_slice_samples": repair_samples,
                "decode": verification,
            }
        )

    repaired_count = int(repaired_mask.sum())
    gap_count = int((~valid_mask).sum())
    valid_count = int(valid_mask.sum())
    fragment_sha = _fragment_digest(values, valid_mask)

    untrusted_intervals = [
        {
            "seq_start": gap["seq_start"],
            "seq_end": gap["seq_end"],
            "start_time": sample_index_to_time(
                meta["start_time"], gap["seq_start"], meta["sample_rate_hz"]
            ),
            "end_time": sample_index_to_time(
                meta["start_time"], gap["seq_end"], meta["sample_rate_hz"]
            ),
            "block_id": gap["block_id"],
            "reason": gap["reason"],
        }
        for gap in gap_records
    ]
    repaired_intervals = [
        {
            "seq_start": rep["seq_start"],
            "seq_end": rep["seq_end"],
            "start_time": sample_index_to_time(
                meta["start_time"], rep["seq_start"], meta["sample_rate_hz"]
            ),
            "end_time": sample_index_to_time(
                meta["start_time"], rep["seq_end"], meta["sample_rate_hz"]
            ),
            "fault_block_id": rep["fault_block_id"],
            "source_block_id": rep["source_block_id"],
            "source_offset_start": rep["source_offset_start"],
            "source_offset_end": rep["source_offset_end"],
        }
        for rep in repair_records
    ]

    if gap_count > 0:
        credibility_status = "degraded"
        statement = (
            f"片段共 {nwin} 个采样：{valid_count - repaired_count} 个直接可信、"
            f"{repaired_count} 个由可信相邻块补齐、{gap_count} 个为无覆盖缺口标记；"
            "存在不可信区间，逐采样比对时缺口位置必须为空标记而非零值。"
        )
    elif repaired_count > 0:
        credibility_status = "repaired"
        statement = (
            f"片段全部 {nwin} 个采样均有可信来源，其中 {repaired_count} 个来自损坏块的"
            "相邻可信块补齐（已标注来源块与块内偏移）；原命中块校验失败已标记。"
        )
    else:
        credibility_status = "trusted"
        statement = f"片段全部 {nwin} 个采样均来自摘要核验通过的命中块，按先写入规则拼接，可信度完整。"

    repair_assist_blocks = sorted({rep["source_block_id"] for rep in repair_records})
    repair_assist_compressed = sum(
        row["payload_bytes"] for row in hit_rows if row["block_id"] in set(repair_assist_blocks)
    )

    account = {
        "hit_blocks": len(hits),
        "blocks_read": blocks_read,
        "blocks_missing": blocks_missing,
        "hit_compressed_bytes": hit_compressed_bytes,
        "hit_raw_bytes": hit_raw_bytes,
        "planned_slice_raw_bytes": planned_slice_bytes,
        "window_raw_bytes": nwin * 4,
        "repair_assist_blocks": len(repair_assist_blocks),
        "repair_assist_compressed_bytes": repair_assist_compressed,
        "repair_extra_blocks": len(extra_blocks),
        "repair_extra_compressed_bytes": extra_bytes,
        "repair_extra_block_ids": [b.block_id for b in extra_blocks],
        "total_decoded_compressed_bytes": hit_compressed_bytes + extra_bytes,
        "total_decoded_raw_bytes": hit_raw_bytes + sum(b.raw_bytes for b in extra_blocks),
        "query_block_compression_ratio": (
            round(hit_raw_bytes / hit_compressed_bytes, 6) if hit_compressed_bytes else 0.0
        ),
        "note": (
            "compressed_bytes 为块载荷实际读取字节（回取解码输入）；raw_bytes 为整块解码输出字节；"
            "planned_slice_raw_bytes 为偏移表窗口切片的逻辑字节；"
            "故障补齐复用命中块计入 repair_assist，计划外额外解码块计入 repair_extra。"
        ),
    }

    baseline_comparison: dict[str, Any] = {}
    if baseline_account:
        overall = baseline_account.get("overall", {})
        channel_row = next(
            (
                ch
                for ch in baseline_account.get("channels", [])
                if ch["station"] == query.station and ch["channel"] == query.channel
            ),
            None,
        )
        total_query_bytes = account["total_decoded_compressed_bytes"]
        archive_base = int(overall.get("total_compressed_bytes", 0))
        channel_base = int((channel_row or {}).get("total_compressed_bytes", 0))
        baseline_comparison = {
            "baseline_archive_blocks": overall.get("total_blocks"),
            "baseline_archive_compressed_bytes": archive_base,
            "baseline_archive_raw_bytes": overall.get("total_raw_bytes"),
            "baseline_channel_blocks": (channel_row or {}).get("total_blocks"),
            "baseline_channel_compressed_bytes": channel_base,
            "baseline_channel_raw_bytes": (channel_row or {}).get("total_raw_bytes"),
            "savings_vs_archive_bytes": archive_base - total_query_bytes,
            "savings_vs_archive_pct": (
                round(100.0 * (1.0 - total_query_bytes / archive_base), 4)
                if archive_base else None
            ),
            "savings_vs_channel_bytes": channel_base - total_query_bytes,
            "savings_vs_channel_pct": (
                round(100.0 * (1.0 - total_query_bytes / channel_base), 4)
                if channel_base else None
            ),
            "interpretation": (
                "全量顺序解码读取归档全部块；本次回取只读取二分命中块"
                "（损坏/缺口补齐复用的邻块已在命中集合内并单独标注），"
                "解码量节省 = 基准总载荷字节 - 本次解码载荷字节。"
            ),
        }

    result = {
        "schema": "gsb-retrieval-result/v1",
        "query_id": query.query_id,
        "scenario": query.scenario,
        "description": query.description,
        "tags": query.tags,
        "request": query.to_dict(),
        "index_conversion": {
            "record_start_time": meta["start_time"],
            "sample_rate_hz": meta["sample_rate_hz"],
            "idx_start": idx_start,
            "idx_end": idx_end,
            "sample_count": nwin,
            "conversion": "time -> Fraction exact sample index, half-open [start,end)",
        },
        "offset_table": [
            {
                "block_id": row["block_id"],
                "block_index": row["block_index"],
                "seq_start": row["seq_start"],
                "seq_end": row["seq_end"],
                "offset_start": row["offset_start"],
                "decode_count": row["decode_count"],
                "window_seq_start": row["window_seq_start"],
                "window_seq_end": row["window_seq_end"],
            }
            for row in hit_rows
        ],
        "hit_blocks": hit_rows,
        "overlap_records": overlap_records,
        "corruption_records": corruption_records,
        "gap_records": gap_records,
        "repair_records": repair_records,
        "adjudications": adjudications,
        "provenance_intervals": provenance_intervals,
        "fragment": {
            "sample_count": nwin,
            "valid_count": valid_count,
            "direct_count": valid_count - repaired_count,
            "repaired_count": repaired_count,
            "gap_count": gap_count,
            "sha256": fragment_sha,
            "npz": f"{paths.OUTPUTS_DIRNAME}/{paths.FRAGMENTS_DIRNAME}/{query.query_id}.npz",
            "gap_encoding": "NPZ valid=0 的位置为缺口标记，values 占位为 0，绝不用零值充当真实采样",
        },
        "credibility": {
            "status": credibility_status,
            "statement": statement,
            "untrusted_intervals": untrusted_intervals,
            "repaired_intervals": repaired_intervals,
        },
        "account": account,
        "baseline_comparison": baseline_comparison,
    }
    outcome = RetrievalOutcome(
        result=result,
        indices=np.arange(idx_start, idx_end, dtype=np.int64),
        values=values,
        valid=valid_mask.astype(np.uint8),
        repaired=repaired_mask.astype(np.uint8),
    )
    return outcome


def persist_outcome(
    run_dir: Path | str,
    outcome: RetrievalOutcome,
    ledger: Ledger | None = None,
) -> tuple[Path, Path]:
    """写回取 JSON、片段 NPZ，并（可选）写入 SQLite 账目。"""
    run_dir = Path(run_dir)
    qid = outcome.result["query_id"]
    json_path = paths.outputs_dir(run_dir) / f"retrieval_{qid}.json"
    dump_json(json_path, outcome.result)
    npz_path = paths.fragments_dir(run_dir) / f"{qid}.npz"
    save_npz_deterministic(
        npz_path,
        indices=outcome.indices.astype(np.int64),
        values=outcome.values.astype(np.int32),
        valid=outcome.valid.astype(np.uint8),
        repaired=outcome.repaired.astype(np.uint8),
    )
    if ledger is not None:
        ledger.upsert_result(outcome.result)
    return json_path, npz_path


def run_query_all(
    sample_dir: Path | str = paths.DEFAULT_SAMPLE_DIR,
    run_dir: Path | str = paths.DEFAULT_RUN_DIR,
    *,
    query_ids: list[str] | None = None,
    use_ledger: bool = True,
) -> dict[str, RetrievalOutcome]:
    """执行 samples 中的全部（或指定）查询并持久化，返回 qid -> outcome。"""
    sample_dir = Path(sample_dir)
    run_dir = Path(run_dir)
    manifest = load_archive_manifest(run_dir)
    record_meta = load_record_meta(sample_dir)
    baseline_path = paths.baseline_dir(run_dir) / paths.BASELINE_ACCOUNT_NAME
    baseline_account = load_json(baseline_path) if baseline_path.exists() else None
    queries_payload = load_json(paths.input_dir(sample_dir) / paths.QUERIES_NAME)
    queries = queries_payload["queries"]
    if query_ids:
        wanted = set(query_ids)
        queries = [q for q in queries if q["query_id"] in wanted]
        missing = wanted - {q["query_id"] for q in queries}
        if missing:
            raise KeyError(f"查询不存在: {sorted(missing)}")

    ledger = Ledger(paths.ledger_path(run_dir)) if use_ledger else None
    outcomes: dict[str, RetrievalOutcome] = {}
    summary_rows = []
    try:
        for raw_query in queries:
            outcome = retrieve_query(
                raw_query,
                manifest,
                run_dir,
                record_meta=record_meta,
                baseline_account=baseline_account,
            )
            persist_outcome(run_dir, outcome, ledger)
            outcomes[outcome.result["query_id"]] = outcome
            res = outcome.result
            summary_rows.append(
                {
                    "query_id": res["query_id"],
                    "scenario": res["scenario"],
                    "station": res["request"]["station"],
                    "channel": res["request"]["channel"],
                    "idx_start": res["index_conversion"]["idx_start"],
                    "idx_end": res["index_conversion"]["idx_end"],
                    "hit_blocks": res["account"]["hit_blocks"],
                    "blocks_read": res["account"]["blocks_read"],
                    "decoded_compressed_bytes": res["account"]["total_decoded_compressed_bytes"],
                    "valid_samples": res["fragment"]["valid_count"],
                    "repaired_samples": res["fragment"]["repaired_count"],
                    "gap_samples": res["fragment"]["gap_count"],
                    "credibility": res["credibility"]["status"],
                    "fragment_sha256": res["fragment"]["sha256"],
                    "json": str(paths.outputs_dir(run_dir) / f"retrieval_{res['query_id']}.json"),
                    "npz": res["fragment"]["npz"],
                }
            )
    finally:
        if ledger is not None:
            ledger.close()
    dump_json(
        paths.outputs_dir(run_dir) / paths.QUERY_RESULTS_NAME,
        {"schema": "gsb-query-results/v1", "query_count": len(summary_rows), "queries": summary_rows},
    )
    return outcomes
