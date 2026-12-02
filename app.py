"""Convenience entry point for the local Flask diagnostic view."""

from gate_wheel.web import create_app

app = create_app("workspace/state.db")


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)

