class FireDrillError(Exception):
    """Base class for user-facing pipeline errors."""


class ConfigError(FireDrillError):
    """A configuration file is missing required data or is invalid."""


class InputError(FireDrillError):
    """An input recording or annotation cannot be read."""
