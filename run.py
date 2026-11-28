"""Convenience launcher for the local Flask diagnostics application."""

from __future__ import annotations

from pathlib import Path

from audiobook_mastering.pipeline import analyze_project
from audiobook_mastering.project import generate_project
from audiobook_mastering.service import DEFAULT_PROJECT_DIR, create_app


def main() -> None:
    project = DEFAULT_PROJECT_DIR
    if not (Path(project) / "manifest.json").exists():
        print(f"Generating fixed-seed project in {project} ...")
        generate_project(project, force=True)
    if not (Path(project) / "results" / "analysis.json").exists():
        print(f"Analyzing project in {project} ...")
        analyze_project(project)
    application = create_app(project)
    application.run(host="127.0.0.1", port=5000, debug=False, use_reloader=False)


if __name__ == "__main__":
    main()
