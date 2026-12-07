"""可识别错误标识：命令行入口据此输出 stderr 并以非零码退出。"""


class ComponentError(Exception):
    def __init__(self, code, filename, detail=""):
        super().__init__(code)
        self.code = code
        self.filename = filename
        self.detail = detail

    def render(self):
        text = "[%s] file=%s" % (self.code, self.filename)
        if self.detail:
            text += " detail=%s" % self.detail
        return text


class InputMissing(ComponentError):
    def __init__(self, filename):
        super().__init__("ERR_INPUT_MISSING", filename)


class FormatError(ComponentError):
    def __init__(self, filename, detail):
        super().__init__("ERR_FORMAT", filename, detail)

