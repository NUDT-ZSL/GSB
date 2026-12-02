"""Application errors with stable CLI exit semantics."""


class DrawSimError(Exception):
    """Base class for expected program failures."""


class InputError(DrawSimError):
    """The caller supplied invalid files, parameters, or CLI values."""
