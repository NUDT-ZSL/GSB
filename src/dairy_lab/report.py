"""诊断 HTML 渲染：把流水线结果 JSON 注入自包含模板。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

TEMPLATE_PATH = Path(__file__).resolve().parent / "diagnostic_template.html"


def render_html(result: dict[str, Any], *, template_path: str | Path | None = None) -> str:
    """返回可离线打开的单文件诊断视图 HTML。"""

    path = Path(template_path) if template_path else TEMPLATE_PATH
    template = path.read_text(encoding="utf-8")
    data_json = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
    # 防止数据中的 </script> 提前闭合脚本标签
    data_json = data_json.replace("</", "<\\/")
    html = template.replace("__DATA_JSON__", data_json)
    html = html.replace("__BATCH_ID__", str(result.get("batch_id", "")))
    return html
