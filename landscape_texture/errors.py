from __future__ import annotations


class LandscapeTextureError(Exception):
    """Base class for all business and runtime errors."""


class BusinessError(LandscapeTextureError):
    def __init__(self, code: str, message: str, details: dict | None = None) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message
        self.details = details or {}

    def to_dict(self) -> dict:
        return {"error_code": self.code, "message": self.message, "details": self.details}


ERROR_CODES = {
    "LT-E1001": "缺少坡向网格（terrain.aspect 为空或缺失），无法计算坡向分量。",
    "LT-E1002": "植被配置条目超出场地高程/坡向网格范围。",
    "LT-E1003": "相机内参或外参维度不符合 3x3/3 维要求。",
    "LT-E1004": "输入样本缺少必需字段或字段类型/取值非法。",
    "LT-E1005": "随机种子、生成步数或纹理块网格参数非法。",
    "LT-E1006": "增量更新依赖关系或基线运行目录无效。",
    "LT-E1007": "持久化文件回读或 SHA-256 校验失败。",
    "LT-E1008": "重投影矩阵或图像采样失败。",
}


def business_error(code: str, details: dict | None = None, message: str | None = None) -> BusinessError:
    return BusinessError(code, message or ERROR_CODES.get(code, "业务输入无效。"), details)
