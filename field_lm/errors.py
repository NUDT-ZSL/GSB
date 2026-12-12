class FieldLMError(RuntimeError):
    """Base class for expected field-LM pipeline errors."""


class InputContractError(FieldLMError):
    pass


class VersionConflictError(FieldLMError):
    pass


class AcceptanceFailed(FieldLMError):
    def __init__(self, report):
        self.report = report
        super().__init__("field-LM acceptance checks failed")
