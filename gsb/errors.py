"""Business errors with stable codes and JSON-pointer locations."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class GsbError(Exception):
    code: str
    location: str
    message: str

    def __str__(self) -> str:
        return f"{self.code} at {self.location}: {self.message}"

    def as_dict(self) -> dict:
        return {
            "code": self.code,
            "location": self.location,
            "message": self.message,
        }


class ProjectError(GsbError):
    def __init__(self, code: str, location: str, message: str):
        super().__init__(code=code, location=location, message=message)


class ModificationError(GsbError):
    def __init__(self, location: str, message: str):
        super().__init__(code="GSB-E150", location=location, message=message)


class ReviewError(GsbError):
    def __init__(self, code: str, location: str, message: str):
        super().__init__(code=code, location=location, message=message)
