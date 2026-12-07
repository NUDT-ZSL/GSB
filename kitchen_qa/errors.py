"""业务错误码与异常定义。"""


class PipelineError(Exception):
    """单条提问隔离处理用异常，携带 E_ 前缀业务码。"""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


E_EMPTY = "E_EMPTY"
E_PUNCT = "E_PUNCT"
E_OVERLONG = "E_OVERLONG"
E_UNKNOWN_PREDICATE = "E_UNKNOWN_PREDICATE"

ERROR_MESSAGES = {
    E_EMPTY: "空句：未提供任何提问文本",
    E_PUNCT: "纯标点句：句子中没有可解析的词语",
    E_OVERLONG: "超长句：长度超过系统允许的单句上限",
    E_UNKNOWN_PREDICATE: "中心谓词未登录：操作动词与状态谓词词表中均不存在该谓词",
}

MAX_SENTENCE_LEN = 80
