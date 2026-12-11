"""Input adapters for requests, matcher parameters, labels and references.

The production path accepts the canonical TSV/JSONL/NPZ forms documented in
``docs/contract.md``.  The adapters intentionally accept several common field
aliases so externally supplied batches can be consumed without rewriting them.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np

from .errors import BatchInputError, ParameterError, ReferenceError


_ALIASES: Dict[str, Tuple[str, ...]] = {
    "seq": (
        "request_seq", "request_sequence", "request_number", "request_index",
        "submit_seq", "submission_seq", "sequence_number", "seq", "sequence",
        "order", "id_order", "请求序号", "请求序号 ".strip(),
    ),
    "request_id": (
        "request_id", "request_identifier", "query_id", "term_id", "identifier",
        "id", "req_id", "请求标识", "请求编号", "术语标识",
    ),
    "fragments": (
        "fragments", "fragment_ids", "term_fragments", "term", "term_string",
        "tokens", "token_ids", "fragment_sequence", "term_sequence", "term_code",
        "术语串", "片段序列", "片段",
    ),
    "valid_len": (
        "valid_len", "valid_length", "effective_len", "effective_length",
        "valid_fragments", "valid_fragment_count", "effective_fragments",
        "有效片段长度", "有效长度", "有效片段",
    ),
    "pad_len": (
        "pad_len", "padding_len", "padding_length", "tail_pad", "tail_padding",
        "padding", "尾部补齐长度", "补齐长度", "尾部补齐",
    ),
    "total_len": (
        "total_len", "total_length", "sequence_len", "fragment_count",
        "总长度", "片段总数",
    ),
    "mask": (
        "mask", "valid_mask", "fragment_mask", "effective_mask", "attention_mask",
        "片段级有效掩码", "有效掩码", "掩码",
    ),
    "arrival_seq": (
        "arrival_seq", "arrival_sequence", "arrival_order", "arrival",
        "arrived_at", "到达序号", "到达顺序",
    ),
}


def _norm_key(value: Any) -> str:
    text = str(value).strip().lstrip("\ufeff")
    text = text.replace("-", "_").replace(" ", "_")
    return text.lower()


_NORMALIZED_ALIASES = {
    field_name: {_norm_key(alias) for alias in aliases}
    for field_name, aliases in _ALIASES.items()
}


def _lookup(row: Dict[Any, Any], field_name: str, default: Any = None) -> Any:
    aliases = _NORMALIZED_ALIASES[field_name]
    for key, value in row.items():
        if _norm_key(key) in aliases:
            return value
    return default


def _as_int(value: Any, *, field_name: str, line: Optional[int], seq: Optional[int] = None) -> int:
    if isinstance(value, (np.integer, int)):
        return int(value)
    if isinstance(value, (np.floating, float)):
        if float(value).is_integer():
            return int(value)
        raise BatchInputError(
            f"{field_name} must be an integer, got {value!r}",
            line=line, field=field_name, request_seq=seq,
        )
    if value is None:
        raise BatchInputError(
            f"missing required field {field_name}", line=line, field=field_name,
            request_seq=seq,
        )
    text = str(value).strip()
    if text == "":
        raise BatchInputError(
            f"{field_name} is empty", line=line, field=field_name, request_seq=seq,
        )
    try:
        return int(text, 10)
    except ValueError:
        try:
            number = float(text)
        except ValueError as exc:
            raise BatchInputError(
                f"{field_name} must be an integer, got {value!r}",
                line=line, field=field_name, request_seq=seq,
            ) from exc
        if not number.is_integer():
            raise BatchInputError(
                f"{field_name} must be an integer, got {value!r}",
                line=line, field=field_name, request_seq=seq,
            )
        return int(number)


def _is_empty(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip() == ""
    if isinstance(value, (list, tuple, np.ndarray)):
        return len(value) == 0
    return False


def _stable_token_id(token: str, vocab_size: int) -> int:
    if vocab_size <= 0:
        raise ValueError("vocab_size must be positive")
    digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(digest, "little") % vocab_size


def parse_fragments(
    value: Any,
    *,
    vocab_size: int,
    token_map: Optional[Dict[str, int]] = None,
    line: Optional[int] = None,
    seq: Optional[int] = None,
) -> List[int]:
    """Parse a variable-length term string into integer fragment ids."""
    if _is_empty(value):
        return []
    if isinstance(value, np.ndarray):
        value = value.tolist()
    if isinstance(value, (list, tuple)):
        tokens = list(value)
    elif isinstance(value, str):
        text = value.strip()
        if text.startswith("[") or text.startswith("("):
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                parsed = None
            if isinstance(parsed, list):
                tokens = parsed
            else:
                tokens = text.replace(",", " ").replace("|", " ").split()
        else:
            tokens = text.replace(",", " ").replace("|", " ").split()
    else:
        tokens = [value]

    result: List[int] = []
    for token in tokens:
        if isinstance(token, (np.integer, int)):
            result.append(int(token))
            continue
        if isinstance(token, (np.floating, float)) and float(token).is_integer():
            result.append(int(token))
            continue
        text = str(token).strip()
        if text == "":
            continue
        try:
            result.append(int(text, 10))
            continue
        except ValueError:
            pass
        if token_map is not None and text in token_map:
            result.append(int(token_map[text]))
        else:
            result.append(_stable_token_id(text, vocab_size))
    return result


def parse_mask(
    value: Any,
    *,
    total_len: int,
    line: Optional[int] = None,
    seq: Optional[int] = None,
) -> Optional[np.ndarray]:
    if value is None or (isinstance(value, str) and value.strip() == ""):
        return None
    if isinstance(value, np.ndarray):
        value = value.tolist()
    if isinstance(value, (list, tuple)):
        tokens = list(value)
    elif isinstance(value, str):
        text = value.strip().lower()
        if any(ch in text for ch in ",;| "):
            tokens = [t for t in text.replace(",", " ").replace(";", " ").replace("|", " ").split() if t]
        else:
            tokens = list(text)
    else:
        tokens = [value]

    if total_len == 0 and len(tokens) == 0:
        return np.zeros(0, dtype=bool)
    if len(tokens) != total_len:
        raise BatchInputError(
            f"mask length {len(tokens)} does not match fragment length {total_len}",
            line=line, field="mask", request_seq=seq,
        )

    mask = np.zeros(total_len, dtype=bool)
    for index, token in enumerate(tokens):
        text = str(token).strip().lower()
        if text in {"1", "true", "t", "yes", "y", "有效"}:
            mask[index] = True
        elif text in {"0", "false", "f", "no", "n", "无效", ""}:
            mask[index] = False
        else:
            try:
                mask[index] = bool(int(text, 10))
            except ValueError as exc:
                raise BatchInputError(
                    f"mask entry {index} is not boolean: {token!r}",
                    line=line, field="mask", request_seq=seq,
                ) from exc
    return mask


@dataclass
class RequestTable:
    seq: np.ndarray
    request_id: List[str]
    valid_len: np.ndarray
    pad_len: np.ndarray
    total_len: np.ndarray
    arrival_line: np.ndarray
    arrival_seq: np.ndarray
    valid_ids: np.ndarray
    valid_offsets: np.ndarray
    total_ids: np.ndarray
    total_offsets: np.ndarray
    total_mask: np.ndarray
    source: Optional[str] = None
    token_map: Dict[str, int] = field(default_factory=dict)

    def __len__(self) -> int:
        return len(self.seq)

    @property
    def n_requests(self) -> int:
        return len(self.seq)

    @property
    def n_total_fragments(self) -> int:
        return int(self.total_offsets[-1]) if len(self.total_offsets) else 0

    @property
    def n_valid_fragments(self) -> int:
        return int(self.valid_offsets[-1]) if len(self.valid_offsets) else 0

    def valid_ids_for(self, position: int) -> np.ndarray:
        start = int(self.valid_offsets[position])
        end = int(self.valid_offsets[position + 1])
        return self.valid_ids[start:end]

    def total_ids_for(self, position: int) -> np.ndarray:
        start = int(self.total_offsets[position])
        end = int(self.total_offsets[position + 1])
        return self.total_ids[start:end]

    def mask_for(self, position: int) -> np.ndarray:
        start = int(self.total_offsets[position])
        end = int(self.total_offsets[position + 1])
        return self.total_mask[start:end]

    def row(self, position: int) -> Dict[str, Any]:
        return {
            "position": position,
            "submission_position": int(self.seq[position]),
            "request_seq": int(self.seq[position]),
            "request_id": self.request_id[position],
            "arrival_line": int(self.arrival_line[position]),
            "arrival_seq": int(self.arrival_seq[position]),
            "valid_len": int(self.valid_len[position]),
            "pad_len": int(self.pad_len[position]),
            "total_len": int(self.total_len[position]),
            "valid_ratio": (
                float(self.valid_len[position]) / float(self.total_len[position])
                if self.total_len[position] else 0.0
            ),
        }


def _row_to_parts(
    row: Dict[Any, Any],
    *,
    line: int,
    fallback_seq: int,
    vocab_size: int,
    token_map: Dict[str, int],
    max_fragments: int,
) -> Dict[str, Any]:
    raw_seq = _lookup(row, "seq", None)
    seq = fallback_seq if raw_seq is None or str(raw_seq).strip() == "" else _as_int(
        raw_seq, field_name="request_seq", line=line,
    )
    if seq < 0:
        raise BatchInputError("request_seq must be non-negative", line=line, field="request_seq", request_seq=seq)

    raw_id = _lookup(row, "request_id", None)
    request_id = str(seq) if raw_id is None else str(raw_id)

    fragments = parse_fragments(
        _lookup(row, "fragments", None),
        vocab_size=vocab_size, token_map=token_map, line=line, seq=seq,
    )
    total_len_raw = _lookup(row, "total_len", None)
    total_len = len(fragments) if total_len_raw is None or str(total_len_raw).strip() == "" else _as_int(
        total_len_raw, field_name="total_len", line=line, seq=seq,
    )
    if total_len != len(fragments):
        raise BatchInputError(
            f"total_len {total_len} does not match parsed fragment count {len(fragments)}",
            line=line, field="total_len", request_seq=seq,
        )
    if total_len > max_fragments:
        raise BatchInputError(
            f"fragment count {total_len} exceeds configured maximum {max_fragments}",
            line=line, field="fragments", request_seq=seq,
        )

    mask = parse_mask(_lookup(row, "mask", None), total_len=total_len, line=line, seq=seq)
    raw_valid = _lookup(row, "valid_len", None)
    raw_pad = _lookup(row, "pad_len", None)
    valid_len = None if raw_valid is None or str(raw_valid).strip() == "" else _as_int(
        raw_valid, field_name="valid_len", line=line, seq=seq,
    )
    pad_len = None if raw_pad is None or str(raw_pad).strip() == "" else _as_int(
        raw_pad, field_name="pad_len", line=line, seq=seq,
    )
    if valid_len is not None and valid_len < 0:
        raise BatchInputError("valid_len must be non-negative", line=line, field="valid_len", request_seq=seq)
    if pad_len is not None and pad_len < 0:
        raise BatchInputError("pad_len must be non-negative", line=line, field="pad_len", request_seq=seq)
    if valid_len is not None and pad_len is not None and valid_len + pad_len != total_len:
        raise BatchInputError(
            f"valid_len + pad_len ({valid_len}+{pad_len}) does not equal total_len {total_len}",
            line=line, field="valid_len/pad_len", request_seq=seq,
        )
    if mask is not None:
        mask_count = int(mask.sum())
        if valid_len is None:
            valid_len = mask_count
        elif valid_len != mask_count:
            raise BatchInputError(
                f"valid_len {valid_len} does not match mask count {mask_count}",
                line=line, field="valid_len", request_seq=seq,
            )
    if valid_len is None and pad_len is not None:
        valid_len = total_len - pad_len
    if pad_len is None and valid_len is not None:
        pad_len = total_len - valid_len
    if valid_len is None and pad_len is None:
        valid_len = total_len
        pad_len = 0
    if mask is None:
        mask = np.zeros(total_len, dtype=bool)
        mask[:valid_len] = True
    if valid_len < 0 or valid_len > total_len:
        raise BatchInputError(
            f"valid_len {valid_len} outside [0,{total_len}]", line=line, field="valid_len", request_seq=seq,
        )
    if pad_len < 0 or pad_len > total_len or valid_len + pad_len != total_len:
        raise BatchInputError(
            f"pad_len {pad_len} inconsistent with total_len {total_len} and valid_len {valid_len}",
            line=line, field="pad_len", request_seq=seq,
        )
    if np.any(mask[:valid_len] != True) or np.any(mask[valid_len:] != False):
        raise BatchInputError(
            "mask must be a tail-padded pattern: all positions before valid_len are effective "
            "and all positions at/after valid_len are padding",
            line=line, field="mask", request_seq=seq,
        )

    raw_arrival = _lookup(row, "arrival_seq", None)
    arrival_seq = fallback_seq if raw_arrival is None or str(raw_arrival).strip() == "" else _as_int(
        raw_arrival, field_name="arrival_seq", line=line, seq=seq,
    )
    return {
        "seq": seq,
        "request_id": request_id,
        "fragments": fragments,
        "valid_len": int(valid_len),
        "pad_len": int(pad_len),
        "total_len": int(total_len),
        "mask": mask,
        "arrival_seq": int(arrival_seq),
        "arrival_line": int(line),
    }


def _from_dict_rows(
    rows: Iterable[Dict[Any, Any]],
    *,
    vocab_size: int,
    token_map: Dict[str, int],
    max_fragments: int,
    source: Optional[str],
) -> RequestTable:
    parsed: List[Dict[str, Any]] = []
    for fallback_seq, (line, row) in enumerate(rows):
        if not isinstance(row, dict):
            raise BatchInputError(
                f"expected an object/row, got {type(row).__name__}", line=line,
            )
        parsed.append(_row_to_parts(
            row, line=line, fallback_seq=fallback_seq, vocab_size=vocab_size,
            token_map=token_map, max_fragments=max_fragments,
        ))
    parsed.sort(key=lambda item: (item["seq"], item["arrival_line"]))
    return _assemble(parsed, source=source, token_map=token_map)


def _assemble(parsed: List[Dict[str, Any]], *, source: Optional[str], token_map: Dict[str, int]) -> RequestTable:
    n = len(parsed)
    if n == 0:
        return RequestTable(
            seq=np.zeros(0, dtype=np.int64),
            request_id=[],
            valid_len=np.zeros(0, dtype=np.int64),
            pad_len=np.zeros(0, dtype=np.int64),
            total_len=np.zeros(0, dtype=np.int64),
            arrival_line=np.zeros(0, dtype=np.int64),
            arrival_seq=np.zeros(0, dtype=np.int64),
            valid_ids=np.zeros(0, dtype=np.int64),
            valid_offsets=np.zeros(1, dtype=np.int64),
            total_ids=np.zeros(0, dtype=np.int64),
            total_offsets=np.zeros(1, dtype=np.int64),
            total_mask=np.zeros(0, dtype=bool),
            source=source,
            token_map=token_map,
        )
    seen: Dict[int, int] = {}
    for item in parsed:
        seq = int(item["seq"])
        if seq in seen:
            raise BatchInputError(
                f"duplicate request_seq {seq}; first seen at line {seen[seq]}, repeated at line {item['arrival_line']}",
                line=item["arrival_line"], field="request_seq", request_seq=seq,
            )
        seen[seq] = int(item["arrival_line"])

    seq = np.asarray([item["seq"] for item in parsed], dtype=np.int64)
    request_id = [item["request_id"] for item in parsed]
    valid_len = np.asarray([item["valid_len"] for item in parsed], dtype=np.int64)
    pad_len = np.asarray([item["pad_len"] for item in parsed], dtype=np.int64)
    total_len = np.asarray([item["total_len"] for item in parsed], dtype=np.int64)
    arrival_line = np.asarray([item["arrival_line"] for item in parsed], dtype=np.int64)
    arrival_seq = np.asarray([item["arrival_seq"] for item in parsed], dtype=np.int64)

    valid_offsets = np.zeros(n + 1, dtype=np.int64)
    valid_offsets[1:] = np.cumsum(valid_len)
    total_offsets = np.zeros(n + 1, dtype=np.int64)
    total_offsets[1:] = np.cumsum(total_len)
    valid_ids = np.empty(int(valid_offsets[-1]), dtype=np.int64)
    total_ids = np.empty(int(total_offsets[-1]), dtype=np.int64)
    total_mask = np.empty(int(total_offsets[-1]), dtype=bool)
    for i, item in enumerate(parsed):
        fragments = np.asarray(item["fragments"], dtype=np.int64)
        mask = np.asarray(item["mask"], dtype=bool)
        v0, v1 = int(valid_offsets[i]), int(valid_offsets[i + 1])
        t0, t1 = int(total_offsets[i]), int(total_offsets[i + 1])
        valid_ids[v0:v1] = fragments[: int(item["valid_len"])]
        total_ids[t0:t1] = fragments
        total_mask[t0:t1] = mask
    return RequestTable(
        seq=seq,
        request_id=request_id,
        valid_len=valid_len,
        pad_len=pad_len,
        total_len=total_len,
        arrival_line=arrival_line,
        arrival_seq=arrival_seq,
        valid_ids=valid_ids,
        valid_offsets=valid_offsets,
        total_ids=total_ids,
        total_offsets=total_offsets,
        total_mask=total_mask,
        source=source,
        token_map=token_map,
    )


def _read_text_rows(path: Path) -> Tuple[List[Tuple[int, Dict[str, Any]]], bool]:
    suffix = path.suffix.lower()
    text = path.read_text(encoding="utf-8-sig")
    stripped = text.lstrip()
    if suffix in {".jsonl", ".ndjson"} or (suffix not in {".json", ".tsv", ".tab", ".csv", ".txt"} and "\n{" in text):
        rows: List[Tuple[int, Dict[str, Any]]] = []
        for line_no, line in enumerate(text.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                value = json.loads(line)
            except json.JSONDecodeError as exc:
                raise BatchInputError(f"invalid JSON: {exc}", line=line_no) from exc
            rows.append((line_no, value))
        return rows, True
    if suffix == ".json" or stripped.startswith("[") or stripped.startswith("{"):
        try:
            value = json.loads(text)
        except json.JSONDecodeError as exc:
            raise BatchInputError(f"invalid JSON: {exc}", line=1) from exc
        if isinstance(value, dict):
            for key in ("requests", "records", "batch", "items", "rows"):
                if key in value and isinstance(value[key], list):
                    value = value[key]
                    break
            else:
                if all(isinstance(v, dict) for v in value.values()):
                    value = list(value.values())
                else:
                    value = [value]
        if not isinstance(value, list):
            raise BatchInputError("JSON input must be a list or an object containing a request list", line=1)
        return [(index + 1, item) for index, item in enumerate(value)], True

    delimiter = "\t" if suffix in {".tsv", ".tab"} else None
    if delimiter is None:
        first = next((line for line in text.splitlines() if line.strip()), "")
        delimiter = "\t" if "\t" in first else ("," if "," in first else None)
    rows = []
    reader = csv.reader(text.splitlines(), delimiter=delimiter or "\t")
    all_rows = [row for row in reader if any(cell.strip() for cell in row)]
    if not all_rows:
        return [], False
    header_like = False
    for cell in all_rows[0]:
        if _norm_key(cell) in set().union(*_NORMALIZED_ALIASES.values()):
            header_like = True
            break
    if header_like:
        header = all_rows[0]
        for line_no, row in enumerate(all_rows[1:], start=2):
            if len(row) != len(header):
                raise BatchInputError(
                    f"expected {len(header)} columns, got {len(row)}",
                    line=line_no,
                )
            rows.append((line_no, {header[i]: row[i] for i in range(len(header))}))
    else:
        positional = ("request_seq", "request_id", "fragments", "valid_len", "pad_len", "mask")
        for line_no, row in enumerate(all_rows, start=1):
            if len(row) > len(positional):
                raise BatchInputError(
                    f"headerless input has {len(row)} columns; expected at most {len(positional)}",
                    line=line_no,
                )
            rows.append((line_no, {positional[i]: row[i] for i in range(len(row))}))
    return rows, False


def load_requests(
    path: str | os.PathLike[str],
    *,
    vocab_size: int,
    token_map: Optional[Dict[str, int]] = None,
    max_fragments: int = 256,
) -> RequestTable:
    path = Path(path)
    if not path.exists():
        raise BatchInputError(f"request file not found: {path}")
    token_map = dict(token_map or {})
    suffix = path.suffix.lower()
    if suffix == ".npz":
        return _load_requests_npz(path, vocab_size=vocab_size, token_map=token_map, max_fragments=max_fragments)
    rows, _ = _read_text_rows(path)
    return _from_dict_rows(
        rows, vocab_size=vocab_size, token_map=token_map,
        max_fragments=max_fragments, source=str(path),
    )


def _load_requests_npz(
    path: Path,
    *,
    vocab_size: int,
    token_map: Dict[str, int],
    max_fragments: int,
) -> RequestTable:
    data = np.load(path, allow_pickle=True)
    keys = set(data.files)

    def pick(*names: str) -> Any:
        for name in names:
            if name in keys:
                return data[name]
        return None

    seq_arr = pick("request_seq", "seq", "sequence", "request_index")
    ids_arr = pick("request_id", "request_ids", "id", "ids")
    frag_arr = pick("fragments", "fragment_ids", "term", "tokens")
    valid_arr = pick("valid_len", "valid_length", "effective_len")
    pad_arr = pick("pad_len", "pad_length", "padding_len")
    mask_arr = pick("mask", "valid_mask", "fragment_mask")
    total_arr = pick("total_len", "lengths", "num_fragments")
    arrival_arr = pick("arrival_seq", "arrival", "arrival_order")
    if frag_arr is None:
        raise BatchInputError(f"{path} does not contain a fragments array")
    n = len(frag_arr)
    rows: List[Tuple[int, Dict[str, Any]]] = []
    for i in range(n):
        row: Dict[str, Any] = {}
        if seq_arr is not None:
            row["request_seq"] = int(seq_arr[i])
        if ids_arr is not None:
            row["request_id"] = str(ids_arr[i])
        value = frag_arr[i]
        if isinstance(value, np.ndarray):
            value = value.tolist()
        row["fragments"] = value
        if valid_arr is not None:
            row["valid_len"] = int(valid_arr[i])
        if pad_arr is not None:
            row["pad_len"] = int(pad_arr[i])
        if mask_arr is not None:
            row["mask"] = np.asarray(mask_arr[i]).tolist()
        if total_arr is not None:
            row["total_len"] = int(total_arr[i])
        if arrival_arr is not None:
            row["arrival_seq"] = int(arrival_arr[i])
        rows.append((i + 1, row))
    return _from_dict_rows(
        rows, vocab_size=vocab_size, token_map=token_map,
        max_fragments=max_fragments, source=str(path),
    )


@dataclass
class MatcherParams:
    score_table: np.ndarray
    bias: np.ndarray
    temperature: float = 1.0
    normalization: str = "mean"
    position_weights: Optional[np.ndarray] = None
    fragment_vocab: Optional[List[str]] = None
    label_names: Optional[List[str]] = None
    source: Optional[str] = None
    meta: Dict[str, Any] = field(default_factory=dict)

    @property
    def vocab_size(self) -> int:
        return int(self.score_table.shape[0])

    @property
    def n_labels(self) -> int:
        return int(self.score_table.shape[1])

    def normalize_denominator(self, counts: np.ndarray) -> np.ndarray:
        counts = np.asarray(counts, dtype=np.float64)
        if self.normalization in {"mean", "average", "avg"}:
            return np.maximum(counts, 1.0)
        return np.ones_like(counts)

    def weights_for(self, length: int) -> np.ndarray:
        if self.position_weights is None:
            return np.ones(length, dtype=np.float64)
        if length > len(self.position_weights):
            return np.concatenate([
                self.position_weights.astype(np.float64, copy=False),
                np.ones(length - len(self.position_weights), dtype=np.float64),
            ])
        return self.position_weights[:length].astype(np.float64, copy=True)


def _pick_mapping(data: Dict[str, Any], names: Sequence[str]) -> Any:
    for name in names:
        if name in data:
            return data[name]
    return None


def _array_from(value: Any, *, name: str) -> np.ndarray:
    try:
        array = np.asarray(value, dtype=np.float64)
    except (TypeError, ValueError) as exc:
        raise ParameterError(f"{name} must be a numeric array") from exc
    if not np.all(np.isfinite(array)):
        raise ParameterError(f"{name} contains non-finite values")
    return array


def load_params(path: str | os.PathLike[str]) -> MatcherParams:
    path = Path(path)
    if not path.exists():
        raise ParameterError(f"matcher parameter file not found: {path}")
    suffix = path.suffix.lower()
    meta: Dict[str, Any] = {}
    if suffix == ".npz":
        data = np.load(path, allow_pickle=True)
        raw = {key: data[key] for key in data.files}
    elif suffix == ".json":
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            for key in ("matcher", "parameters", "params", "weights"):
                if key in raw and isinstance(raw[key], dict):
                    meta = {k: v for k, v in raw.items() if k != key}
                    raw = raw[key]
                    break
        if not isinstance(raw, dict):
            raise ParameterError("matcher JSON must be an object")
    else:
        raise ParameterError(f"unsupported matcher parameter format: {path.suffix}")

    score_value = _pick_mapping(raw, ("score_table", "fragment_label_scores", "scores", "W"))
    frag_emb = _pick_mapping(raw, (
        "fragment_embedding", "frag_embedding", "term_embedding", "token_embedding",
        "fragment_embeddings", "E",
    ))
    label_emb = _pick_mapping(raw, (
        "label_embedding", "candidate_embedding", "label_embeddings", "U",
    ))
    if score_value is None:
        if frag_emb is None or label_emb is None:
            raise ParameterError(
                "matcher parameters need score_table, or both fragment_embedding and label_embedding"
            )
        frag_emb = _array_from(frag_emb, name="fragment_embedding")
        label_emb = _array_from(label_emb, name="label_embedding")
        if frag_emb.ndim != 2 or label_emb.ndim != 2 or frag_emb.shape[1] != label_emb.shape[1]:
            raise ParameterError(
                f"embedding shapes must be [V,D] and [L,D], got {frag_emb.shape} and {label_emb.shape}"
            )
        score_table = frag_emb @ label_emb.T
    else:
        score_table = _array_from(score_value, name="score_table")
    if score_table.ndim != 2:
        raise ParameterError(f"score_table must be 2-D, got shape {score_table.shape}")
    if score_table.shape[0] <= 0 or score_table.shape[1] <= 0:
        raise ParameterError("score_table cannot have a zero dimension")

    bias_value = _pick_mapping(raw, ("label_bias", "bias", "candidate_bias", "b"))
    if bias_value is None:
        bias = np.zeros(score_table.shape[1], dtype=np.float64)
    else:
        bias = _array_from(bias_value, name="label_bias").reshape(-1)
        if len(bias) != score_table.shape[1]:
            raise ParameterError(
                f"label_bias length {len(bias)} does not match {score_table.shape[1]} labels"
            )

    temp_value = _pick_mapping(raw, ("temperature", "score_temperature", "tau"))
    temperature = 1.0 if temp_value is None else float(np.asarray(temp_value).reshape(-1)[0])
    if not np.isfinite(temperature) or temperature <= 0:
        raise ParameterError(f"temperature must be positive and finite, got {temperature!r}")

    norm_value = _pick_mapping(raw, ("normalization", "pooling", "reduce"))
    if norm_value is None:
        normalization = "mean"
    elif isinstance(norm_value, bytes):
        normalization = norm_value.decode("utf-8")
    else:
        normalization = str(np.asarray(norm_value).reshape(-1)[0])
    normalization = normalization.strip().lower()
    if normalization not in {"mean", "average", "avg", "sum", "none"}:
        raise ParameterError(f"unsupported normalization {normalization!r}")

    pos_value = _pick_mapping(raw, ("position_weights", "fragment_weights", "position_weight"))
    position_weights = None if pos_value is None else _array_from(
        pos_value, name="position_weights"
    ).reshape(-1)

    fvocab = _pick_mapping(raw, ("fragment_vocab", "token_vocab", "tokens"))
    fragment_vocab = None
    if fvocab is not None:
        fragment_vocab = [str(item) for item in np.asarray(fvocab, dtype=object).reshape(-1).tolist()]

    lnames = _pick_mapping(raw, ("label_names", "labels", "candidate_names", "vocab"))
    label_names = None
    if lnames is not None:
        values = np.asarray(lnames, dtype=object).reshape(-1).tolist()
        label_names = [str(item) for item in values]

    for key, value in raw.items():
        if isinstance(value, (str, int, float, bool)):
            meta[key] = value
    return MatcherParams(
        score_table=score_table.astype(np.float64, copy=False),
        bias=bias.astype(np.float64, copy=False),
        temperature=temperature,
        normalization=normalization,
        position_weights=position_weights,
        fragment_vocab=fragment_vocab,
        label_names=label_names,
        source=str(path),
        meta=meta,
    )


def load_labels(path: str | os.PathLike[str] | None, n_labels: int) -> Tuple[List[str], Dict[str, int]]:
    labels: List[str] = []
    token_map: Dict[str, int] = {}
    if path is not None:
        path = Path(path)
        if not path.exists():
            raise ParameterError(f"label vocabulary not found: {path}")
        suffix = path.suffix.lower()
        if suffix == ".json":
            value = json.loads(path.read_text(encoding="utf-8-sig"))
            if isinstance(value, dict):
                for key in ("labels", "vocab", "candidates", "tag_vocabulary"):
                    if key in value:
                        value = value[key]
                        break
                else:
                    value = list(value.values())
            if not isinstance(value, list):
                raise ParameterError("label JSON must be a list or an object containing a label list")
            for item in value:
                if isinstance(item, dict):
                    name = item.get("label", item.get("name", item.get("text", item.get("candidate"))))
                    if name is None:
                        raise ParameterError("label object is missing a label/name field")
                    labels.append(str(name))
                else:
                    labels.append(str(item))
        elif suffix == ".npz":
            data = np.load(path, allow_pickle=True)
            key = next((k for k in ("labels", "vocab", "candidate_names") if k in data.files), None)
            if key is None:
                raise ParameterError("label NPZ does not contain labels")
            labels = [str(item) for item in np.asarray(data[key], dtype=object).reshape(-1).tolist()]
        else:
            text = path.read_text(encoding="utf-8-sig")
            delimiter = "\t" if suffix in {".tsv", ".tab"} else None
            if delimiter is None:
                first = next((line for line in text.splitlines() if line.strip()), "")
                delimiter = "\t" if "\t" in first else ","
            for row in csv.reader(text.splitlines(), delimiter=delimiter):
                if not row or not any(cell.strip() for cell in row):
                    continue
                first = row[0].strip()
                if _norm_key(first) in {"label_id", "label_index", "id", "index", "label"}:
                    continue
                labels.append(row[-1].strip() if len(row) > 1 else first)
                if len(row) > 1:
                    token_map[first] = len(token_map)
    if not labels:
        labels = [f"label_{index:03d}" for index in range(n_labels)]
    if len(labels) < n_labels:
        labels.extend(f"label_{index:03d}" for index in range(len(labels), n_labels))
    elif len(labels) > n_labels:
        labels = labels[:n_labels]
    for index, name in enumerate(labels):
        token_map.setdefault(name, index)
    return labels, token_map


@dataclass
class Reference:
    seq: np.ndarray
    probabilities: Optional[np.ndarray]
    rankings: Optional[np.ndarray]
    top_indices: Optional[np.ndarray]
    top_probabilities: Optional[np.ndarray]
    segment_totals: Optional[np.ndarray] = None
    segment_offsets: Optional[np.ndarray] = None
    segment_values: Optional[np.ndarray] = None
    segment_candidate_indices: Optional[np.ndarray] = None
    valid_lengths: Optional[np.ndarray] = None
    source: Optional[str] = None
    meta: Dict[str, Any] = field(default_factory=dict)

    def index_of_seq(self) -> Dict[int, int]:
        return {int(seq): index for index, seq in enumerate(self.seq.tolist())}


def _npz_pick(data: Any, *names: str) -> Any:
    for name in names:
        if name in data.files:
            return data[name]
    return None


def load_reference(path: str | os.PathLike[str]) -> Reference:
    path = Path(path)
    if not path.exists():
        raise ReferenceError(f"reference not found: {path}")
    suffix = path.suffix.lower()
    if suffix == ".npz":
        data = np.load(path, allow_pickle=True)
        seq = _npz_pick(data, "request_seq", "seq", "sequence", "request_index")
        if seq is None:
            raise ReferenceError("reference NPZ is missing request_seq")
        seq = np.asarray(seq, dtype=np.int64)
        order = np.argsort(seq, kind="stable")
        seq = seq[order]
        probs = _npz_pick(data, "probabilities", "probs", "probability")
        rankings = _npz_pick(data, "rankings", "ranking", "order", "orders")
        top_indices = _npz_pick(data, "top_indices", "candidate_indices", "topk_indices", "indices")
        top_probs = _npz_pick(data, "top_probabilities", "candidate_probabilities", "topk_probabilities")
        totals = _npz_pick(data, "segment_totals", "contribution_totals")
        seg_offsets = _npz_pick(data, "segment_offsets", "valid_offsets")
        seg_values = _npz_pick(data, "segment_contributions", "segment_values")
        seg_candidates = _npz_pick(data, "segment_candidate_indices", "segment_indices")
        valid_lengths = _npz_pick(data, "valid_lengths", "valid_len")

        def reorder(value: Any) -> Any:
            if value is None:
                return None
            array = np.asarray(value)
            return array[order]

        reordered_offsets = None
        reordered_segments = None
        if seg_offsets is not None and seg_values is not None:
            old_offsets = np.asarray(seg_offsets, dtype=np.int64)
            old_values = np.asarray(seg_values)
            lengths = np.diff(old_offsets)
            reordered_lengths = lengths[order]
            reordered_offsets = np.zeros(len(reordered_lengths) + 1, dtype=np.int64)
            reordered_offsets[1:] = np.cumsum(reordered_lengths)
            pieces = []
            for source_index in order.tolist():
                start = int(old_offsets[source_index])
                end = int(old_offsets[source_index + 1])
                pieces.append(old_values[start:end])
            reordered_segments = (
                np.concatenate(pieces, axis=0) if pieces
                else old_values[:0]
            )
        return Reference(
            seq=seq,
            probabilities=reorder(probs),
            rankings=reorder(rankings),
            top_indices=reorder(top_indices),
            top_probabilities=reorder(top_probs),
            segment_totals=reorder(totals),
            segment_offsets=reordered_offsets,
            segment_values=reordered_segments,
            segment_candidate_indices=None if seg_candidates is None else np.asarray(seg_candidates, dtype=np.int64),
            valid_lengths=None if valid_lengths is None else np.asarray(valid_lengths, dtype=np.int64)[order],
            source=str(path),
        )

    if suffix in {".json", ".jsonl", ".ndjson"}:
        text = path.read_text(encoding="utf-8-sig")
        if suffix in {".jsonl", ".ndjson"}:
            rows = [json.loads(line) for line in text.splitlines() if line.strip()]
        else:
            value = json.loads(text)
            if isinstance(value, dict):
                for key in ("requests", "records", "reference", "items"):
                    if key in value and isinstance(value[key], list):
                        value = value[key]
                        break
                else:
                    value = list(value.values())
            rows = value
        records = []
        for row in rows:
            seq = int(row.get("request_seq", row.get("seq", row.get("request_index"))))
            candidates = row.get("candidates", row.get("results", []))
            if not isinstance(candidates, list):
                candidates = []
            records.append((seq, candidates))
        records.sort(key=lambda item: item[0])
        seq = np.asarray([item[0] for item in records], dtype=np.int64)
        width = max((len(item[1]) for item in records), default=0)
        top_indices = np.full((len(records), width), -1, dtype=np.int64)
        top_probs = np.zeros((len(records), width), dtype=np.float64)
        for i, (_, candidates) in enumerate(records):
            enriched = []
            for rank, item in enumerate(candidates):
                if isinstance(item, dict):
                    idx = int(item.get("label_index", item.get("index", item.get("candidate_index", -1))))
                    prob = float(item.get("probability", item.get("prob", item.get("score", 0.0))))
                    rank_value = int(item.get("rank", rank + 1))
                else:
                    idx, prob, rank_value = int(item), 0.0, rank + 1
                enriched.append((rank_value, idx, prob))
            enriched.sort(key=lambda item: item[0])
            for j, (_, idx, prob) in enumerate(enriched[:width]):
                top_indices[i, j] = idx
                top_probs[i, j] = prob
        return Reference(
            seq=seq,
            probabilities=None,
            rankings=None,
            top_indices=top_indices,
            top_probabilities=top_probs,
            source=str(path),
        )
    raise ReferenceError(f"unsupported reference format: {path.suffix}")


def discover_file(root: str | os.PathLike[str], patterns: Sequence[str]) -> Optional[Path]:
    root = Path(root)
    if not root.exists():
        return None
    for pattern in patterns:
        matches = sorted(root.glob(pattern))
        files = [path for path in matches if path.is_file()]
        if files:
            return files[0]
    return None

