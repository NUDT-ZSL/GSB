"""业务错误码定义与异常类型。

错误码在 CLI / HTTP 接口中统一分离返回，便于训练侧与资料员核对：
- E_DIM：向量维度不一致或向量无法解析；
- E_LABEL：事件类型标签为空；
- E_THRESH：相似度阈值越界（不在 [0, 1]）；
- E_SEED：采样种子缺失或非法；
- 其余为输入文件 / 报文层面的辅助错误码。
"""

from __future__ import annotations


class BusinessError(Exception):
    """携带业务错误码的异常。"""

    def __init__(self, code: str, message: str, http_status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status

    def to_dict(self) -> dict:
        return {"ok": False, "error_code": self.code, "message": self.message}


E_DIM = "E_DIM"
E_LABEL = "E_LABEL"
E_THRESH = "E_THRESH"
E_SEED = "E_SEED"
E_BAD_JSON = "E_BAD_JSON"
E_MANIFEST_NOT_FOUND = "E_MANIFEST_NOT_FOUND"
E_CONFIG_NOT_FOUND = "E_CONFIG_NOT_FOUND"
E_BAD_CONFIG = "E_BAD_CONFIG"
E_BAD_REQUEST = "E_BAD_REQUEST"
E_EMPTY_DATASET = "E_EMPTY_DATASET"
E_INTERNAL = "E_INTERNAL"

# 坏样本跳过记录中使用的原因码（与业务错误码分离但复用同一套编码）
SKIP_CODES = {
    E_DIM: "向量维度不一致或向量字段非法",
    E_LABEL: "事件类型标签为空",
    "E_SAMPLE_ID": "样本编号缺失",
}
