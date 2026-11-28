#!/usr/bin/env python3
from __future__ import annotations

import os

from ceramic_restoration.api import create_app


app = create_app(auto_bootstrap=False)


if __name__ == "__main__":
    host = os.environ.get("CERAMIC_HOST", "127.0.0.1")
    port = int(os.environ.get("CERAMIC_PORT", "5000"))
    app.run(host=host, port=port, debug=False)
