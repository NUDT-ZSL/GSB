"""PyTorch 关联压缩算子：段内排序、行内 TopK、偏移账本与 Scatter 写入。

排序规则（确定性）：每个地物行内按 ``置信度降序``，置信度相同按
``观测编号升序``。实现方式为三次稳定排序的字典序归并：先按观测编号
升序稳定排序，再按置信度降序稳定排序，最后按地物行升序稳定排序；
稳定排序保证后一次排序不会破坏前一次的次序。

压缩布局为单段连续数组，行 ``r`` 的区间是 ``[offsets[r], offsets[r+1])``，
其中 ``offsets`` 由逐行保留数量前缀归约得到；空行与全丢弃行保留零长度
区间，偏移与相邻行相等且连续，不产生空洞。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
import torch

from .builder import AssociationSet
from .errors import Diagnostic, E_LAYOUT, E_OFFSET, error_diagnostic


@dataclass
class Anomaly:
    """一条布局/顺序异常，可直接进入异常行清单。"""

    check: str
    kind: str
    row: int
    fid: int | None
    position: int | None
    message: str
    expected: Any = None
    actual: Any = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "check": self.check,
            "kind": self.kind,
            "row": int(self.row),
            "feature_id": None if self.fid is None else int(self.fid),
            "position": None if self.position is None else int(self.position),
            "message": self.message,
            "expected": self.expected,
            "actual": self.actual,
        }


@dataclass
class CompressionResult:
    ok: bool
    error_code: str | None = None
    diagnostics: list[Diagnostic] = field(default_factory=list)
    offsets: np.ndarray | None = None
    kept_counts: np.ndarray | None = None
    comp_row: np.ndarray | None = None
    comp_fid: np.ndarray | None = None
    comp_oid: np.ndarray | None = None
    comp_frame: np.ndarray | None = None
    comp_conf: np.ndarray | None = None
    comp_time: np.ndarray | None = None
    comp_src_pos: np.ndarray | None = None
    selection: list[dict[str, Any]] = field(default_factory=list)
    tie_decisions: list[dict[str, Any]] = field(default_factory=list)
    anomalies: list[Anomaly] = field(default_factory=list)
    ledger_check: dict[str, Any] = field(default_factory=dict)
    validation: dict[str, Any] = field(default_factory=dict)


def verify_offset_ledger(
    offsets: np.ndarray, kept_counts: np.ndarray
) -> dict[str, Any]:
    """校验偏移账本与逐行保留数量的前缀归约是否一致。

    不一致时返回 ``E_OFFSET`` 与首个偏离行 ``first_row``。
    """

    offsets = np.asarray(offsets, dtype=np.int64).reshape(-1)
    lengths = np.asarray(kept_counts, dtype=np.int64).reshape(-1)
    row_count = int(len(lengths))

    if offsets.size != row_count + 1:
        return {
            "ok": False,
            "code": E_OFFSET,
            "first_row": 0,
            "reason": "offset_length_mismatch",
            "message": f"偏移长度 {offsets.size} 不等于行数+1 ({row_count + 1})",
            "expected": row_count + 1,
            "actual": int(offsets.size),
        }
    if offsets[0] != 0:
        return {
            "ok": False,
            "code": E_OFFSET,
            "first_row": 0,
            "reason": "start_offset_not_zero",
            "message": "首个行偏移必须为 0",
            "expected": 0,
            "actual": int(offsets[0]),
        }

    prefix = np.zeros(row_count + 1, dtype=np.int64)
    prefix[1:] = np.cumsum(lengths)
    for row in range(row_count):
        # 优先核对每行起始偏移是否等于逐行保留数量的前缀和，
        # 这样篡改 offsets[r] 时首个偏离行就是 r。
        if offsets[row] != prefix[row]:
            return {
                "ok": False,
                "code": E_OFFSET,
                "first_row": row,
                "reason": "offset_prefix_mismatch",
                "message": f"第 {row} 行起始偏移与前缀和不一致",
                "expected": int(prefix[row]),
                "actual": int(offsets[row]),
            }
    for row in range(row_count):
        segment_length = int(offsets[row + 1] - offsets[row])
        if segment_length != int(lengths[row]):
            return {
                "ok": False,
                "code": E_OFFSET,
                "first_row": row,
                "reason": "segment_length_mismatch",
                "message": f"第 {row} 行偏移区间长度与保留数量不一致",
                "expected": int(lengths[row]),
                "actual": segment_length,
            }
    total = int(lengths.sum())
    if int(offsets[-1]) != total:
        return {
            "ok": False,
            "code": E_OFFSET,
            "first_row": max(row_count - 1, 0),
            "reason": "total_offset_mismatch",
            "message": "末偏移总量不等于全部保留候选数",
            "expected": total,
            "actual": int(offsets[-1]),
        }
    return {"ok": True, "code": None, "first_row": None, "reason": None, "total": total}


def check_ledger_monotonic(
    offsets: np.ndarray,
    kept_counts: np.ndarray,
    row_fids: np.ndarray | None = None,
    table_len: int | None = None,
) -> list[Anomaly]:
    """核对偏移与行分段的单调一致性（要求 5）。

    检测类型：``offset_regression``（相邻偏移倒退）、``index_out_of_bounds``
    （偏移越界）、``offset_hole``（区间比保留段长，出现空洞）、
    ``interval_overlap``（区间比保留段短，分段重叠/索引越界风险）。
    零长度行的相邻相等偏移是合法衔接，不计为异常。
    """

    anomalies: list[Anomaly] = []
    offsets = np.asarray(offsets, dtype=np.int64).reshape(-1)
    lengths = np.asarray(kept_counts, dtype=np.int64).reshape(-1)
    row_count = int(len(lengths))

    def fid_of(row: int) -> int | None:
        if row_fids is None or row < 0 or row >= len(row_fids):
            return None
        return int(row_fids[row])

    if offsets.size != row_count + 1:
        anomalies.append(
            Anomaly(
                check="ledger",
                kind="offset_length_mismatch",
                row=-1,
                fid=None,
                position=None,
                message=f"偏移长度 {offsets.size} 与行数 {row_count} 不匹配",
                expected=row_count + 1,
                actual=int(offsets.size),
            )
        )
        return anomalies

    for row in range(row_count):
        start = int(offsets[row])
        end = int(offsets[row + 1])
        kept = int(lengths[row])
        fid = fid_of(row)

        if start < 0:
            anomalies.append(
                Anomaly("bounds", "index_out_of_bounds", row, fid, start,
                        f"第 {row} 行起始偏移为负: {start}", expected=">=0", actual=start)
            )
        if end < start:
            anomalies.append(
                Anomaly(
                    check="monotonic",
                    kind="offset_regression",
                    row=row,
                    fid=fid,
                    position=start,
                    message=f"相邻行偏移非递增（倒退）: offsets[{row + 1}]={end} < offsets[{row}]={start}",
                    expected=f"offsets[{row + 1}] >= {start}",
                    actual=end,
                )
            )
        if table_len is not None and end > table_len:
            anomalies.append(
                Anomaly("bounds", "index_out_of_bounds", row, fid, end,
                        f"第 {row} 行结束偏移 {end} 超出压缩表长度 {table_len}",
                        expected=f"<= {table_len}", actual=end)
            )

        delta = end - start
        if end >= start and delta != kept:
            if delta > kept:
                kind = "offset_hole"
                message = f"第 {row} 行偏移区间 [{start},{end}) 长度 {delta} 大于保留数 {kept}，存在空洞"
            else:
                kind = "interval_overlap"
                message = f"第 {row} 行偏移区间 [{start},{end}) 长度 {delta} 小于保留数 {kept}，分段重叠或行内索引越界"
            anomalies.append(
                Anomaly("segment", kind, row, fid, end, message,
                        expected=kept, actual=delta)
            )
    return anomalies


def validate_compressed(
    *,
    offsets: np.ndarray,
    kept_counts: np.ndarray,
    row_fids: np.ndarray,
    comp_row: np.ndarray,
    comp_fid: np.ndarray,
    comp_oid: np.ndarray,
    comp_frame: np.ndarray,
    comp_conf: np.ndarray,
    n_obs: int | None = None,
    n_frames: int | None = None,
) -> dict[str, Any]:
    """写入后逐行校验：降序、平局次序、区间不越界/不重叠、引用范围。"""

    anomalies = check_ledger_monotonic(
        offsets, kept_counts, row_fids=row_fids, table_len=int(offsets[-1]) if len(offsets) else 0
    )
    offsets = np.asarray(offsets, dtype=np.int64)
    total = int(offsets[-1]) if len(offsets) else 0
    row_count = len(row_fids)

    for row in range(row_count):
        start = int(offsets[row])
        end = int(offsets[row + 1])
        fid = int(row_fids[row])
        if start == end:
            continue

        confs = comp_conf[start:end]
        oids = comp_oid[start:end]
        rows = comp_row[start:end]
        fids = comp_fid[start:end]

        if np.any(rows != row):
            bad_local = int(np.flatnonzero(rows != row)[0])
            anomalies.append(
                Anomaly("scatter", "row_label_mismatch", row, fid, start + bad_local,
                        f"压缩槽位 {start + bad_local} 的行标签为 {int(rows[bad_local])}，应为 {row}",
                        expected=row, actual=int(rows[bad_local]))
            )
        if np.any(fids != fid):
            bad_local = int(np.flatnonzero(fids != fid)[0])
            anomalies.append(
                Anomaly("scatter", "feature_id_mismatch", row, fid, start + bad_local,
                        f"压缩槽位 {start + bad_local} 的地物编号为 {int(fids[bad_local])}，应为 {fid}",
                        expected=fid, actual=int(fids[bad_local]))
            )

        for local in range(end - start - 1):
            left = float(confs[local])
            right = float(confs[local + 1])
            if left < right:
                anomalies.append(
                    Anomaly(
                        "order",
                        "conf_not_descending",
                        row,
                        fid,
                        start + local,
                        f"第 {row} 行（地物 {fid}）行内置信度在槽位 {start + local} 处出现升序冲突: {left} < {right}",
                        expected=f"conf[{start + local}] >= conf[{start + local + 1}]",
                        actual=[left, right],
                    )
                )
                break
        for local in range(end - start - 1):
            if float(confs[local]) == float(confs[local + 1]) and int(oids[local]) > int(oids[local + 1]):
                anomalies.append(
                    Anomaly(
                        "order",
                        "tie_order_violation",
                        row,
                        fid,
                        start + local,
                        f"第 {row} 行（地物 {fid}）平局置信度未按观测编号升序: oid {int(oids[local])} > {int(oids[local + 1])}",
                        expected=f"oid[{start + local}] <= oid[{start + local + 1}]",
                        actual=[int(oids[local]), int(oids[local + 1])],
                    )
                )
                break

        if n_obs is not None and (np.any(oids < 0) or np.any(oids >= n_obs)):
            bad = int(np.flatnonzero((oids < 0) | (oids >= n_obs))[0])
            anomalies.append(
                Anomaly("reference", "observation_index_out_of_bounds", row, fid, start + bad,
                        f"第 {row} 行观测编号 {int(oids[bad])} 超出 [0, {n_obs})",
                        expected=f"0 <= oid < {n_obs}", actual=int(oids[bad]))
            )
        if n_frames is not None:
            frames = comp_frame[start:end]
            if np.any(frames < 0) or np.any(frames >= n_frames):
                bad = int(np.flatnonzero((frames < 0) | (frames >= n_frames))[0])
                anomalies.append(
                    Anomaly("reference", "frame_index_out_of_bounds", row, fid, start + bad,
                            f"第 {row} 行帧号 {int(frames[bad])} 超出 [0, {n_frames})",
                            expected=f"0 <= frame < {n_frames}", actual=int(frames[bad]))
                )

    anomalies.sort(
        key=lambda item: (
            item.row if item.row >= 0 else 10**9,
            item.position if item.position is not None else 10**12,
        )
    )
    first_conflict = anomalies[0].to_dict() if anomalies else None
    return {
        "ok": not anomalies,
        "anomaly_count": len(anomalies),
        "anomaly_rows": sorted({item.row for item in anomalies if item.row >= 0}),
        "anomaly_feature_ids": sorted(
            {item.fid for item in anomalies if item.fid is not None}
        ),
        "first_conflict": first_conflict,
        "anomalies": [item.to_dict() for item in anomalies],
        "anomaly_objects": anomalies,
        "table_length": total,
    }


def _build_tie_decisions(
    *,
    sorted_row: np.ndarray,
    sorted_oid: np.ndarray,
    sorted_conf: np.ndarray,
    segment_start: np.ndarray,
    row_counts: np.ndarray,
    row_fids: np.ndarray,
) -> tuple[list[dict[str, Any]], np.ndarray]:
    """扫描排序后分段中的等置信度组，生成平局裁决记录与逐候选裁决依据。"""

    n_total = int(len(sorted_row))
    tie_basis = np.full(n_total, "confidence_descending", dtype=object)
    decisions: list[dict[str, Any]] = []
    for row in range(len(row_counts)):
        start = int(segment_start[row])
        end = start + int(row_counts[row])
        cursor = start
        while cursor < end:
            confidence = sorted_conf[cursor]
            group_end = cursor + 1
            while group_end < end and sorted_conf[group_end] == confidence:
                group_end += 1
            if group_end - cursor > 1:
                tied_obs = [int(value) for value in sorted_oid[cursor:group_end]]
                decisions.append(
                    {
                        "row": row,
                        "feature_id": int(row_fids[row]),
                        "confidence": float(confidence),
                        "tie_size": group_end - cursor,
                        "tied_observation_ids": tied_obs,
                        "resolved_order_observation_ids": tied_obs,
                        "ranks_in_row": [int(position - start) for position in range(cursor, group_end)],
                        "rule": "confidence_equal -> observation_id_ascending",
                        "selection_effect": "组内按观测编号升序占据 TopK 名额",
                    }
                )
                for position in range(cursor, group_end):
                    tie_basis[position] = "tie_confidence_equal_resolved_by_observation_id_asc"
            cursor = group_end
    return decisions, tie_basis


def compress_associations(
    associations: AssociationSet,
    row_topk: np.ndarray | None = None,
    device: str = "cpu",
) -> CompressionResult:
    """执行段内排序、TopK 选择、偏移归约与 Scatter 压缩写入。"""

    assoc = associations
    diagnostics: list[Diagnostic] = []
    n_rows = int(assoc.n_features)
    n_candidates = int(assoc.conf.shape[0])
    caps = np.asarray(
        assoc.row_topk if row_topk is None else row_topk, dtype=np.int64
    )
    if caps.shape != (n_rows,):
        return CompressionResult(
            ok=False,
            error_code=E_INPUT,
            diagnostics=[error_diagnostic(E_INPUT, "每行保留上限长度与地物行数不一致",
                                           expected=n_rows, actual=int(caps.shape[0]))],
        )

    row_tensor = torch.from_numpy(np.ascontiguousarray(assoc.row)).to(device)
    fid_tensor = torch.from_numpy(np.ascontiguousarray(assoc.fid)).to(device)
    oid_tensor = torch.from_numpy(np.ascontiguousarray(assoc.oid)).to(device)
    frame_tensor = torch.from_numpy(np.ascontiguousarray(assoc.frame)).to(device)
    conf_tensor = torch.from_numpy(
        np.ascontiguousarray(assoc.conf, dtype=np.float64)
    ).to(device)
    time_tensor = torch.from_numpy(
        np.ascontiguousarray(assoc.obs_time, dtype=np.float64)
    ).to(device)
    src_tensor = torch.arange(n_candidates, dtype=torch.int64, device=device)
    cap_tensor = torch.from_numpy(np.ascontiguousarray(caps)).to(device)

    # 三次稳定排序实现 (row asc, conf desc, oid asc) 的字典序。
    by_oid = torch.argsort(oid_tensor, stable=True)
    by_conf = torch.argsort(-conf_tensor[by_oid], stable=True)
    order = by_oid[by_conf]
    by_row = torch.argsort(row_tensor[order], stable=True)
    order = order[by_row]

    sorted_row = row_tensor[order]
    sorted_fid = fid_tensor[order]
    sorted_oid = oid_tensor[order]
    sorted_frame = frame_tensor[order]
    sorted_conf = conf_tensor[order]
    sorted_time = time_tensor[order]
    sorted_src = src_tensor[order]

    row_counts_tensor = torch.bincount(sorted_row, minlength=n_rows)
    row_counts = row_counts_tensor.detach().cpu().numpy().astype(np.int64)
    segment_start_tensor = torch.cumsum(row_counts_tensor, dim=0) - row_counts_tensor
    segment_start = segment_start_tensor.detach().cpu().numpy().astype(np.int64)

    global_positions = torch.arange(n_candidates, dtype=torch.int64, device=device)
    local_rank = global_positions - segment_start_tensor[sorted_row]
    cap_per_candidate = cap_tensor[sorted_row]
    kept_mask = local_rank < cap_per_candidate

    kept_counts_tensor = torch.bincount(sorted_row[kept_mask], minlength=n_rows)
    kept_counts = kept_counts_tensor.detach().cpu().numpy().astype(np.int64)
    offsets = np.concatenate(([0], np.cumsum(kept_counts))).astype(np.int64)
    total_kept = int(kept_counts.sum())

    ledger_check = verify_offset_ledger(offsets, kept_counts)
    if not ledger_check["ok"]:
        diagnostics.append(
            error_diagnostic(E_OFFSET, ledger_check["message"], **{
                key: value for key, value in ledger_check.items()
                if key in ("first_row", "reason", "expected", "actual")
            })
        )
        return CompressionResult(
            ok=False, error_code=E_OFFSET, diagnostics=diagnostics,
            offsets=offsets, kept_counts=kept_counts, ledger_check=ledger_check,
        )

    start_tensor = torch.from_numpy(offsets[:n_rows]).to(device)
    destination = start_tensor[sorted_row[kept_mask]] + local_rank[kept_mask]
    destination_np = destination.detach().cpu().numpy().astype(np.int64)

    if destination_np.size != total_kept:
        return CompressionResult(
            ok=False, error_code=E_OFFSET,
            diagnostics=[error_diagnostic(E_OFFSET, "Scatter 目标位置数量与保留数不一致",
                                           expected=total_kept, actual=int(destination_np.size))],
            offsets=offsets, kept_counts=kept_counts, ledger_check=ledger_check,
        )
    if destination_np.size and (
        int(destination_np.min()) < 0
        or int(destination_np.max()) >= total_kept
        or int(np.unique(destination_np).size) != total_kept
    ):
        first_bad = int(np.flatnonzero(
            (destination_np < 0) | (destination_np >= total_kept)
        )[0]) if destination_np.size else -1
        diagnostics.append(
            error_diagnostic(E_OFFSET, "Scatter 目标偏移越界或存在重复目标槽位",
                             first_bad_index=first_bad,
                             min_dst=int(destination_np.min()) if destination_np.size else None,
                             max_dst=int(destination_np.max()) if destination_np.size else None,
                             n_unique=int(np.unique(destination_np).size))
        )
        return CompressionResult(
            ok=False, error_code=E_OFFSET, diagnostics=diagnostics,
            offsets=offsets, kept_counts=kept_counts, ledger_check=ledger_check,
        )

    # ---- Scatter 写入连续压缩行存储 -----------------------------------
    comp_row = torch.empty(total_kept, dtype=torch.int64, device=device)
    comp_fid = torch.empty(total_kept, dtype=torch.int64, device=device)
    comp_oid = torch.empty(total_kept, dtype=torch.int64, device=device)
    comp_frame = torch.empty(total_kept, dtype=torch.int64, device=device)
    comp_conf = torch.empty(total_kept, dtype=torch.float64, device=device)
    comp_time = torch.empty(total_kept, dtype=torch.float64, device=device)
    comp_src_pos = torch.empty(total_kept, dtype=torch.int64, device=device)

    comp_row.scatter_(0, destination, sorted_row[kept_mask])
    comp_fid.scatter_(0, destination, sorted_fid[kept_mask])
    comp_oid.scatter_(0, destination, sorted_oid[kept_mask])
    comp_frame.scatter_(0, destination, sorted_frame[kept_mask])
    comp_conf.scatter_(0, destination, sorted_conf[kept_mask])
    comp_time.scatter_(0, destination, sorted_time[kept_mask])
    comp_src_pos.scatter_(0, destination, sorted_src[kept_mask])

    comp_row_np = comp_row.detach().cpu().numpy()
    comp_fid_np = comp_fid.detach().cpu().numpy()
    comp_oid_np = comp_oid.detach().cpu().numpy()
    comp_frame_np = comp_frame.detach().cpu().numpy()
    comp_conf_np = comp_conf.detach().cpu().numpy()
    comp_time_np = comp_time.detach().cpu().numpy()
    comp_src_np = comp_src_pos.detach().cpu().numpy()

    sorted_row_np = sorted_row.detach().cpu().numpy()
    sorted_fid_np = sorted_fid.detach().cpu().numpy()
    sorted_oid_np = sorted_oid.detach().cpu().numpy()
    sorted_frame_np = sorted_frame.detach().cpu().numpy()
    sorted_conf_np = sorted_conf.detach().cpu().numpy()
    sorted_time_np = sorted_time.detach().cpu().numpy()
    sorted_src_np = sorted_src.detach().cpu().numpy()
    rank_np = local_rank.detach().cpu().numpy()
    kept_np = kept_mask.detach().cpu().numpy()
    cap_np = cap_per_candidate.detach().cpu().numpy()

    tie_decisions, tie_basis = _build_tie_decisions(
        sorted_row=sorted_row_np,
        sorted_oid=sorted_oid_np,
        sorted_conf=sorted_conf_np,
        segment_start=segment_start,
        row_counts=row_counts,
        row_fids=assoc.feature_id,
    )

    # ---- 全量选择记录（保留 + 丢弃，按原始观测顺序输出） --------------
    selection_by_src: list[dict[str, Any]] = [None] * n_candidates  # type: ignore[list-item]
    for position in range(n_candidates):
        src_position = int(sorted_src_np[position])
        cap = int(cap_np[position])
        selected = bool(kept_np[position])
        if selected:
            decision = "kept_topk"
        elif cap == 0:
            decision = "dropped_row_cap_zero"
        else:
            decision = "dropped_rank_over_topk"
        selection_by_src[src_position] = {
            "src_pos": src_position,
            "row": int(sorted_row_np[position]),
            "feature_id": int(sorted_fid_np[position]),
            "observation_id": int(sorted_oid_np[position]),
            "frame_id": int(sorted_frame_np[position]),
            "confidence": float(sorted_conf_np[position]),
            "obs_time": float(sorted_time_np[position]),
            "rank_in_row": int(rank_np[position]),
            "keep_cap": cap,
            "selected": selected,
            "selection": decision,
            "tie_basis": str(tie_basis[position]),
        }
    selection = [record for record in selection_by_src if record is not None]

    validation = validate_compressed(
        offsets=offsets,
        kept_counts=kept_counts,
        row_fids=assoc.feature_id,
        comp_row=comp_row_np,
        comp_fid=comp_fid_np,
        comp_oid=comp_oid_np,
        comp_frame=comp_frame_np,
        comp_conf=comp_conf_np,
        n_obs=int(assoc.obs_id.shape[0]),
        n_frames=int(assoc.frame_id.shape[0]),
    )
    anomalies: list[Anomaly] = list(validation["anomaly_objects"])

    ok = bool(ledger_check["ok"] and validation["ok"])
    error_code = None if ok else E_LAYOUT
    if not validation["ok"]:
        first = validation["first_conflict"]
        diagnostics.append(
            error_diagnostic(
                E_LAYOUT,
                f"压缩表布局校验发现 {validation['anomaly_count']} 个异常",
                anomaly_rows=validation["anomaly_rows"],
                first_conflict=first,
            )
        )
    return CompressionResult(
        ok=ok,
        error_code=error_code,
        diagnostics=diagnostics,
        offsets=offsets,
        kept_counts=kept_counts,
        comp_row=comp_row_np,
        comp_fid=comp_fid_np,
        comp_oid=comp_oid_np,
        comp_frame=comp_frame_np,
        comp_conf=comp_conf_np,
        comp_time=comp_time_np,
        comp_src_pos=comp_src_np,
        selection=selection,
        tie_decisions=tie_decisions,
        anomalies=anomalies,
        ledger_check=ledger_check,
        validation=validation,
    )
