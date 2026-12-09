"""Window-scoped tensor cache with auditable reuse/drop events."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import torch


@dataclass
class CacheEntry:
    sample_id: str
    batch_id: str
    window_id: str
    window_index: int
    microbatch_id: str
    tensor_name: str
    tensor: torch.Tensor
    stored_event_index: int
    reused: bool = False
    reuse_count: int = 0


class WindowTensorCache:
    """Strictly window-scoped cache.

    A lookup from any other window is treated as an invalid reuse attempt and
    returns ``None``; it can never return another window's tensor.
    """

    def __init__(
        self,
        *,
        batch_id: str,
        window_id: str,
        window_index: int,
        events: list[dict[str, Any]] | None = None,
    ) -> None:
        self.batch_id = str(batch_id)
        self.window_id = str(window_id)
        self.window_index = int(window_index)
        self.events = events if events is not None else []
        self.entries: dict[str, CacheEntry] = {}
        self.cross_window_attempts = 0
        self.drop_count = 0
        self.reuse_count = 0
        self.store_count = 0
        self.closed = False

    def _event(self, event: dict[str, Any]) -> None:
        event["event_index"] = len(self.events)
        self.events.append(event)

    def put(
        self,
        *,
        sample_id: str,
        microbatch_id: str,
        tensor_name: str,
        tensor: torch.Tensor,
    ) -> CacheEntry:
        if self.closed:
            raise RuntimeError("cannot store into a closed window cache")
        stored = tensor.detach().clone().contiguous()
        entry = CacheEntry(
            sample_id=str(sample_id),
            batch_id=self.batch_id,
            window_id=self.window_id,
            window_index=self.window_index,
            microbatch_id=str(microbatch_id),
            tensor_name=str(tensor_name),
            tensor=stored,
            stored_event_index=len(self.events),
        )
        self.entries[str(sample_id)] = entry
        self.store_count += 1
        self._event(
            {
                "kind": "store",
                "batch_id": self.batch_id,
                "window_id": self.window_id,
                "window_index": self.window_index,
                "microbatch_id": str(microbatch_id),
                "sample_id": str(sample_id),
                "tensor_name": str(tensor_name),
                "dtype": str(stored.dtype).replace("torch.", ""),
                "shape": list(stored.shape),
                "n_elements": int(stored.numel()),
                "owner_window": self.window_id,
                "reason": "encoder_output_bound_to_sample_and_window",
            }
        )
        return entry

    def get(
        self,
        *,
        sample_id: str,
        window_id: str,
        microbatch_id: str,
        candidate_count: int,
        require_reuse: bool = True,
    ) -> torch.Tensor | None:
        if self.closed:
            self.cross_window_attempts += 1
            self._event(
                {
                    "kind": "cross_window_miss",
                    "batch_id": self.batch_id,
                    "window_id": str(window_id),
                    "owner_window": self.window_id,
                    "microbatch_id": str(microbatch_id),
                    "sample_id": str(sample_id),
                    "reason": "cache_window_closed",
                }
            )
            return None
        if str(window_id) != self.window_id:
            self.cross_window_attempts += 1
            self._event(
                {
                    "kind": "cross_window_miss",
                    "batch_id": self.batch_id,
                    "window_id": str(window_id),
                    "owner_window": self.window_id,
                    "microbatch_id": str(microbatch_id),
                    "sample_id": str(sample_id),
                    "reason": "window_id_mismatch",
                }
            )
            return None
        entry = self.entries.get(str(sample_id))
        if entry is None:
            if require_reuse:
                self._event(
                    {
                        "kind": "cache_miss",
                        "batch_id": self.batch_id,
                        "window_id": self.window_id,
                        "microbatch_id": str(microbatch_id),
                        "sample_id": str(sample_id),
                        "reason": "entry_absent",
                    }
                )
            return None
        if entry.window_id != self.window_id:
            self.cross_window_attempts += 1
            self._event(
                {
                    "kind": "cross_window_miss",
                    "batch_id": self.batch_id,
                    "window_id": self.window_id,
                    "owner_window": entry.window_id,
                    "microbatch_id": str(microbatch_id),
                    "sample_id": str(sample_id),
                    "reason": "entry_owner_mismatch",
                }
            )
            return None
        entry.reused = True
        entry.reuse_count += int(candidate_count)
        self.reuse_count += 1
        self._event(
            {
                "kind": "reuse",
                "batch_id": self.batch_id,
                "window_id": self.window_id,
                "window_index": self.window_index,
                "source_microbatch_id": entry.microbatch_id,
                "consumer_microbatch_id": str(microbatch_id),
                "sample_id": str(sample_id),
                "embedding_sample_id": entry.sample_id,
                "tensor_name": entry.tensor_name,
                "owner_window": entry.window_id,
                "candidate_count": int(candidate_count),
                "reason": "same_sample_same_window_candidate_expansion",
            }
        )
        return entry.tensor

    def drop_window(self, *, reason: str = "window_boundary") -> None:
        if self.closed:
            return
        for entry in sorted(self.entries.values(), key=lambda item: item.sample_id):
            self.drop_count += 1
            self._event(
                {
                    "kind": "drop",
                    "batch_id": self.batch_id,
                    "window_id": self.window_id,
                    "window_index": self.window_index,
                    "microbatch_id": entry.microbatch_id,
                    "sample_id": entry.sample_id,
                    "tensor_name": entry.tensor_name,
                    "owner_window": entry.window_id,
                    "was_reused": bool(entry.reused),
                    "reuse_count": int(entry.reuse_count),
                    "reason": reason,
                }
            )
        self.entries.clear()
        self.closed = True
