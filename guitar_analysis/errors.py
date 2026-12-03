"""Business error codes used by the analysis pipeline."""

from __future__ import annotations

from dataclasses import dataclass


ERROR_MESSAGES = {
    "GDA-E001": "逐音标注缺失或缺少必填字段",
    "GDA-E002": "标注声明的采样率与录音头实际采样率不一致",
    "GDA-E003": "未能稳定追踪到前三个共振峰",
    "GDA-E004": "音段中没有可用于分析的浊音帧",
    "GDA-E005": "音频文件不存在、格式不支持或不是单声道",
    "GDA-E006": "起止时刻无效或音段过短",
    "GDA-E007": "有效谐波不足，无法拟合谐波衰减",
    "GDA-E008": "缺少对应的琴体尺寸与材料记录",
}


@dataclass(frozen=True)
class BusinessError(Exception):
    code: str
    detail: str

    @property
    def message(self) -> str:
        return ERROR_MESSAGES.get(self.code, "未定义业务错误")

    def as_dict(self) -> dict[str, str]:
        return {
            "code": self.code,
            "message": self.message,
            "detail": self.detail,
        }

