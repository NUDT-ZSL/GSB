from __future__ import annotations

import argparse
import os

import uvicorn


def main() -> None:
    parser = argparse.ArgumentParser(description="司法取证声纹验证 HTTP 服务")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument(
        "--db",
        default=os.getenv("VOICE_FORENSICS_DB", "data/voice_forensics.sqlite3"),
    )
    parser.add_argument("--reload", action="store_true")
    args = parser.parse_args()
    os.environ["VOICE_FORENSICS_DB"] = args.db
    uvicorn.run(
        "voice_forensics.api:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
    )


if __name__ == "__main__":
    main()
