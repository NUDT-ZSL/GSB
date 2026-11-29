"""交通调度 Schema 注册与适配内核（仅标准库）。"""

from .adapter import adapt_message, build_mapping, render_manifest
from .core import SchemaRegistry, VersionRejected
from .diagnostics import Diagnostics
from .loader import load_topic_chain, load_topic_schema
from .validate import validate_message

__all__ = [
    "SchemaRegistry", "VersionRejected", "Diagnostics",
    "load_topic_schema", "load_topic_chain",
    "validate_message", "adapt_message", "build_mapping", "render_manifest",
]
