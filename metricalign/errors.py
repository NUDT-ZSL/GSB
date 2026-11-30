"""稳定的业务错误码与整数退出码定义。"""


class BizError(Exception):
    """所有可预期的清单/输入错误都抛出该异常或其子类。"""

    code = "ERR_UNKNOWN"
    exit_code = 1

    def __init__(self, message, detail=None):
        super().__init__(message)
        self.message = message
        self.detail = detail


class ManifestError(BizError):
    code = "ERR_MANIFEST"
    exit_code = 5


class DuplicateExperimentError(BizError):
    code = "ERR_DUPLICATE_EXPERIMENT_ID"
    exit_code = 2


class BadTimestampError(BizError):
    code = "ERR_BAD_TIMESTAMP"
    exit_code = 3


class EmptyMetricsError(BizError):
    code = "ERR_EMPTY_METRICS"
    exit_code = 4


EXIT_CODES = {
    "OK": 0,
    DuplicateExperimentError.code: DuplicateExperimentError.exit_code,
    BadTimestampError.code: BadTimestampError.exit_code,
    EmptyMetricsError.code: EmptyMetricsError.exit_code,
    ManifestError.code: ManifestError.exit_code,
}

