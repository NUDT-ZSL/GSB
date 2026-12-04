"""测试共享夹具：临时数据目录、Flask 测试客户端、真实线程 HTTP 服务。"""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any

import pytest
from werkzeug.serving import make_server

logging.getLogger("werkzeug").setLevel(logging.ERROR)

from rvs.catalog import MANIFEST_DOCUMENT
from rvs.schema import validate_manifest_document
from rvs.server import create_app
from rvs.store import VersionStore


@pytest.fixture()
def data_dir(tmp_path: Path) -> Path:
    return tmp_path / "data"


@pytest.fixture()
def store(data_dir: Path) -> VersionStore:
    return VersionStore(data_dir)


@pytest.fixture()
def app(store: VersionStore):
    return create_app(store=store)


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture()
def imported_client(client):
    response = client.post("/api/import", json=MANIFEST_DOCUMENT)
    assert response.status_code == 201, response.get_data(as_text=True)
    return client


@pytest.fixture()
def live_factory(tmp_path: Path):
    """启动带清单基线的真实线程化 HTTP 服务，返回 (base_url, store) 的工厂。"""

    servers: list[Any] = []

    def _start(name: str = "live") -> tuple[str, VersionStore]:
        live_data = tmp_path / name
        live_store = VersionStore(live_data)
        live_store.import_manifest(validate_manifest_document(MANIFEST_DOCUMENT))
        live_app = create_app(store=live_store)
        server = make_server("127.0.0.1", 0, live_app, threaded=True)
        thread = threading.Thread(target=server.serve_forever, name=f"rvs-live-{name}", daemon=True)
        thread.start()
        servers.append(server)
        return f"http://127.0.0.1:{server.server_port}", live_store

    yield _start

    for server in servers:
        try:
            server.shutdown()
            server.server_close()
        except Exception:  # noqa: BLE001 - 测试清理尽力而为
            pass
