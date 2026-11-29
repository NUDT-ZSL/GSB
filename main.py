"""Convenience ASGI entry point: ``uvicorn main:app``."""

from kitchen.api import app

__all__ = ["app"]


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8000)
