"""Flask development entry point: ``python3 app.py``."""

from __future__ import annotations

import os
from pathlib import Path

from buoy_diag.web import create_app


app = create_app(
    db_path=Path(os.environ.get("BUOY_DB", "var/buoy_monitor.sqlite3")),
    results_root=Path(os.environ.get("BUOY_RESULTS", "results")),
    data_root=Path(os.environ.get("BUOY_DATA", "data")),
)


if __name__ == "__main__":
    app.run(host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "5055")), debug=False)
