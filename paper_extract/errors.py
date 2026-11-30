"""Business errors that do not abort a batch."""

from __future__ import annotations


class InputError(Exception):
    """A recoverable sample-level input error with a stable business code."""

    def __init__(self, code: str, message: str, *, stage: str = "input") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.stage = stage

    def to_dict(self) -> dict[str, str]:
        return {"error_code": self.code, "stage": self.stage, "message": self.message}


E_MISSING_IMAGE = "E_MISSING_IMAGE"
E_IMAGE_DECODE = "E_IMAGE_DECODE"
E_MISSING_OCR = "E_MISSING_OCR"
E_INVALID_OCR = "E_INVALID_OCR"
E_INVALID_CAPTIONS = "E_INVALID_CAPTIONS"
E_INVALID_MANIFEST = "E_INVALID_MANIFEST"
E_INVALID_CONFIG = "E_INVALID_CONFIG"
E_NO_DOCUMENTS = "E_NO_DOCUMENTS"
E_OUTPUT_WRITE = "E_OUTPUT_WRITE"
E_PAGE_PROCESSING = "E_PAGE_PROCESSING"

