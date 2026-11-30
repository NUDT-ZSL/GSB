"""Development entry point for the local storyboard workbench."""

from __future__ import annotations

import argparse

from workbench import create_app


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5000)
    parser.add_argument("--debug", action="store_true")
    arguments = parser.parse_args()
    app = create_app()
    app.run(
        host=arguments.host,
        port=arguments.port,
        debug=arguments.debug,
        use_reloader=False,
    )


if __name__ == "__main__":
    main()
