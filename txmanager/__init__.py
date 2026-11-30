"""Nested-savepoint transaction manager for the cold-chain handover case."""

from .errors import TxManagerError
from .engine import TransactionManager

__all__ = ["TransactionManager", "TxManagerError"]
__version__ = "1.0.0"
