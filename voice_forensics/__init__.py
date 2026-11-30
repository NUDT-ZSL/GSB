"""Channel-robust forensic speaker verification."""

from .config import FeatureConfig, VerificationConfig
from .errors import AppError

__all__ = ["FeatureConfig", "VerificationConfig", "AppError"]
__version__ = "1.0.0"
