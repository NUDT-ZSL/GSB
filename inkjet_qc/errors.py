"""业务错误码定义，异常输入统一抛出 InkjetQCError 而非静默跳过。"""


class InkjetQCError(Exception):
    def __init__(self, code, message):
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message


E_SEED_INVALID = "E_SEED_INVALID"
E_IMAGE_INVALID = "E_IMAGE_INVALID"
E_LINEBOX_INVALID = "E_LINEBOX_INVALID"
E_BEAM_INVALID = "E_BEAM_INVALID"
E_THRESHOLD_INVALID = "E_THRESHOLD_INVALID"
E_FRAME_INVALID = "E_FRAME_INVALID"
E_BATCH_INVALID = "E_BATCH_INVALID"
E_ALPHABET_UNSUPPORTED = "E_ALPHABET_UNSUPPORTED"
E_OUTPUT_INVALID = "E_OUTPUT_INVALID"
E_RECORD_NOT_FOUND = "E_RECORD_NOT_FOUND"
