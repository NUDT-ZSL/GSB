#!/usr/bin/env python3
"""Root CLI wrapper for the field recording migration kernel."""

from field_migration import (
    MigrationError,
    ValidationError,
    build_plan,
    build_report,
    execute_plan,
    generate_scenario,
    load_state,
    resume_plan,
    validate_scenario,
)
from field_migration.cli import main

__all__ = [
    "MigrationError",
    "ValidationError",
    "build_plan",
    "build_report",
    "execute_plan",
    "generate_scenario",
    "load_state",
    "main",
    "resume_plan",
    "validate_scenario",
]

if __name__ == "__main__":
    raise SystemExit(main())

