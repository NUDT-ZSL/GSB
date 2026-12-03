"""Cave survey ambient-occlusion diagnostic toolkit.

Deterministic cave generator -> depth/normal buffers -> hemisphere AO and
contact shadows -> edge-preserving denoise -> occlusion boundaries ->
incremental recompute -> SQLite station store -> Flask/ASCII diagnostics.
"""

__version__ = "1.0.0"
