"""Start the local layout service or run workbench commands."""

from __future__ import annotations

import argparse
import sys

from dive_workbench.cli import main as cli_main
from dive_workbench.webapp import create_app, ensure_demo_project


app = create_app()


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] in {
        "build",
        "report",
        "render",
        "revise",
        "verify",
        "determinism",
    }:
        return cli_main(sys.argv[1:])

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5000)
    parser.add_argument("--debug", action="store_true")
    parser.add_argument("--no-bootstrap", action="store_true")
    args = parser.parse_args()
    if not args.no_bootstrap:
        project_path = ensure_demo_project()
        print(f"project ready: {project_path}")
    print(f"serving http://{args.host}:{args.port}")
    app.run(host=args.host, port=args.port, debug=args.debug, use_reloader=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
