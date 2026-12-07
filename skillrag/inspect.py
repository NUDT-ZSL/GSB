from .inspect_cli import inspect_evidence, inspect_sample, inspect_skill, main

__all__ = ["inspect_sample", "inspect_skill", "inspect_evidence", "main"]

if __name__ == "__main__":
    raise SystemExit(main())
