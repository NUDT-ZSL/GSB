"""业务错误码与诊断信息。

所有可预期的输入/资源问题都抛出 :class:`ShipDefectError`，携带稳定的
错误码，调用方（CLI、脚本）据此输出可读诊断，而不是静默吞掉问题。
"""

from __future__ import annotations


# ---- 错误码表（码值稳定，写入报告与日志，禁止随意改动） ----
E_REPORT_TOO_LONG = "E_LEN_001"          # 超长报告，超过允许的最大令牌数
E_EMPTY_PARAGRAPH = "E_PARA_002"         # 出现空段落
E_NO_DEFECT_TOKEN = "E_WIN_003"          # 窗口内没有任何缺陷标记令牌
E_BUDGET_TOO_SMALL = "E_MEM_004"         # 显存预算过小，batch=1 也放不下
E_EMPTY_LABELS = "E_LABEL_005"           # 验证/训练事件为空，无法计算 F1
E_CONFIG_MISMATCH = "E_CONF_006"         # 对照实验配置不一致
E_BAD_PARAM = "E_PARAM_007"              # 非法入参


_MESSAGES = {
    E_REPORT_TOO_LONG: "报告超长：令牌数超过 max_tokens 上限",
    E_EMPTY_PARAGRAPH: "报告包含空段落：段落切分后存在零长度片段",
    E_NO_DEFECT_TOKEN: "窗口无缺陷令牌：窗口中全部是普通描述令牌",
    E_BUDGET_TOO_SMALL: "显存预算过小：即使 batch_size=1 的最低需求仍超出预算",
    E_EMPTY_LABELS: "标签为空：没有任何缺陷事件，F1 无定义",
    E_CONFIG_MISMATCH: "配置不一致：对照实验必须使用相同数据顺序与初始化",
    E_BAD_PARAM: "非法参数",
}


class ShipDefectError(Exception):
    """带稳定业务错误码的异常。"""

    def __init__(self, code: str, detail: str = ""):
        self.code = code
        self.detail = detail
        message = f"[{code}] {_MESSAGES.get(code, '未知错误')}"
        if detail:
            message = f"{message} | {detail}"
        super().__init__(message)


def fail(code: str, detail: str = "") -> "ShipDefectError":
    """构造异常，便于 ``raise fail(...)`` 写法。"""
    return ShipDefectError(code, detail)
