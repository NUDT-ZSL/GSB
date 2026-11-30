"""业务错误码定义。所有异常输入都通过 PetMotionError 抛出，带稳定错误码。"""

ERR_NO_PET = "E1001"           # 首帧中找不到宠物主体
ERR_TEXT_PARSE = "E1002"       # 行为描述无法解析出动作
ERR_TEXT_DIRECTION = "E1003"   # 行为描述无法解析出方向参数
ERR_FRAME_RANGE = "E1004"      # 输出帧数超出允许范围
ERR_CONFIG = "E1005"           # 其它配置非法（步长/阈值等）
ERR_STATE = "E1006"            # 增量状态文件损坏或与输入不匹配
ERR_REPLAY = "E1007"           # 日志重放结果与记录不一致


class PetMotionError(Exception):
    """带业务错误码的异常，message 为面向开发者的中文说明。"""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(f"[{code}] {message}")
