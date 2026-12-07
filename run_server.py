from __future__ import annotations

import os

import uvicorn


if __name__ == "__main__":
    uvicorn.run(
        "app.main:app",
        host=os.environ.get("ARCHIVE_HOST", "127.0.0.1"),
        port=int(os.environ.get("ARCHIVE_PORT", "8000")),
        reload=False,
        log_level=os.environ.get("ARCHIVE_LOG_LEVEL", "info"),
    )
