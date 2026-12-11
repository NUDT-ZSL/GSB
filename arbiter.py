"""Compatibility facade for callers that import ``arbiter`` directly."""

from observatory_arbiter import *  # noqa: F401,F403
from observatory_arbiter.api import (  # noqa: F401
    arbitrate,
    arbitrate_bundle,
    arbitrate_files,
    run_batch,
)
from observatory_arbiter.cli import main  # noqa: F401


if __name__ == "__main__":
    raise SystemExit(main())
