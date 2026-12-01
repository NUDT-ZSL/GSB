"""Business error type carrying an ``E_`` prefixed machine-readable code."""

from __future__ import annotations


class PipelineError(Exception):
    """Expected, user-facing pipeline failure.

    ``code`` is always an ``E_`` prefixed business code that is written to
    stderr by the CLI so callers (and acceptance scripts) can match it.
    """

    def __init__(self, code: str, message: str, exit_code: int = 2):
        if not code.startswith("E_"):
            code = f"E_{code}"
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.exit_code = exit_code


def err_camera_missing(detail: str) -> PipelineError:
    return PipelineError(
        "E_CAMERA_PARAMS_MISSING",
        f"相机参数缺失或不合法：camera 需要包含正数 fx/fy/cx/cy（{detail}）",
    )


def err_frame_size_mismatch(expected: tuple[int, int], actual: tuple[int, int],
                            source: str = "input frames") -> PipelineError:
    return PipelineError(
        "E_FRAME_SIZE_MISMATCH",
        f"输入帧尺寸与生成器设定不符：期望 {expected[1]}x{expected[0]} "
        f"(HxW)，{source} 实际为 {actual[1]}x{actual[0]}；"
        f"请检查参数 width/height 或输入序列",
    )
