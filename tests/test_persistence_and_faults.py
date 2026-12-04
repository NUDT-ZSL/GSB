"""业务要求 3/6：原子写失败回滚、重启恢复与版本延续、损坏存储拒绝启动。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from rvs.catalog import MANIFEST_DOCUMENT
from rvs.schema import validate_manifest_document
from rvs.seed import build_config
from rvs.server import create_app
from rvs.store import (
    StoreStartupError,
    StoreWriteError,
    VersionStore,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
O1 = "TURBINE-HL-01"


def _imported_store(data_dir: Path) -> VersionStore:
    store = VersionStore(data_dir)
    store.import_manifest(validate_manifest_document(MANIFEST_DOCUMENT))
    return store


def test_restart_recovers_versions_content_and_audits(tmp_path):
    data_dir = tmp_path / "data"
    store1 = _imported_store(data_dir)
    app1 = create_app(store=store1)
    client1 = app1.test_client()

    ok = client1.post(
        f"/api/objects/{O1}/updates",
        json={"resourceVersion": 1, "terminalId": "terminal-A", "config": build_config(O1, 4.99)},
    )
    assert ok.status_code == 200
    conflict = client1.post(
        f"/api/objects/{O1}/updates",
        json={"resourceVersion": 1, "terminalId": "terminal-B", "config": build_config(O1, 3.1)},
    )
    assert conflict.status_code == 409
    audit_id = conflict.get_json()["auditId"]

    # 模拟服务重启：同一数据目录重新加载存储文件
    store2 = VersionStore(data_dir)
    app2 = create_app(store=store2)
    client2 = app2.test_client()

    record = client2.get(f"/api/objects/{O1}").get_json()
    assert record["resourceVersion"] == 2
    assert record["monitoringParameters"]["vibrationThreshold"]["value"] == 4.99

    audits = client2.get(f"/api/objects/{O1}/audits").get_json()["audits"]
    assert [a["auditId"] for a in audits] == [audit_id]
    assert audits[0]["terminalId"] == "terminal-B"

    # 版本号在恢复基础上继续递增，不回退初始版本
    continue_update = client2.post(
        f"/api/objects/{O1}/updates",
        json={"resourceVersion": 2, "terminalId": "terminal-C", "config": build_config(O1, 5.2)},
    )
    assert continue_update.status_code == 200
    assert continue_update.get_json()["resourceVersion"] == 3

    store3 = VersionStore(data_dir)
    assert store3.get_object(O1)["resourceVersion"] == 3
    assert store3.get_object(O1)["monitoringParameters"]["vibrationThreshold"]["value"] == 5.2


def test_failed_write_rolls_back_version_and_content(imported_client, store, monkeypatch):
    real_atomic_write = VersionStore._atomic_write
    state = {"calls": 0}

    def flaky_atomic_write(self, new_state):  # noqa: ANN001
        state["calls"] += 1
        if state["calls"] == 1:
            raise StoreWriteError(self.path, "模拟存储文件短暂不可读")
        return real_atomic_write(self, new_state)

    monkeypatch.setattr(VersionStore, "_atomic_write", flaky_atomic_write)

    response = imported_client.post(
        f"/api/objects/{O1}/updates",
        json={"resourceVersion": 1, "terminalId": "terminal-A", "config": build_config(O1, 8.88)},
    )
    assert response.status_code == 500
    assert response.get_json()["error"]["code"] == "STORE_WRITE_FAILED"

    # 失败后对象仍停留在旧版本、旧内容
    record = store.get_object(O1)
    assert record["resourceVersion"] == 1
    assert record["monitoringParameters"]["vibrationThreshold"]["value"] == 4.5

    monkeypatch.setattr(VersionStore, "_atomic_write", real_atomic_write)

    # 恢复后用旧版本号再次提交仍可成功，版本从 1 正常递增到 2（无跳号/撕裂）
    retry = imported_client.post(
        f"/api/objects/{O1}/updates",
        json={"resourceVersion": 1, "terminalId": "terminal-A", "config": build_config(O1, 8.88)},
    )
    assert retry.status_code == 200, retry.get_data(as_text=True)
    assert retry.get_json()["resourceVersion"] == 2
    assert store.get_object(O1)["monitoringParameters"]["vibrationThreshold"]["value"] == 8.88


def test_atomic_replace_failure_keeps_previous_file_and_cleans_temp(tmp_path, monkeypatch):
    store = _imported_store(tmp_path)
    store_path = tmp_path / "store.json"
    before_bytes = store_path.read_bytes()

    def fake_replace(src, dst):  # noqa: ANN001
        raise OSError("simulated os.replace failure")

    monkeypatch.setattr("rvs.store.os.replace", fake_replace)
    with pytest.raises(StoreWriteError):
        store._atomic_write({"schemaVersion": 1, "objects": {}})
    monkeypatch.undo()

    assert store_path.read_bytes() == before_bytes
    assert list(tmp_path.glob(".store-*.tmp")) == []


@pytest.mark.parametrize(
    "content,fragment",
    [
        ("{broken json,,,", "JSON 语法损坏"),
        (json.dumps({"schemaVersion": 999, "objects": {}}), "未知 schema 版本 999"),
        (json.dumps({"objects": {}}), "缺少 schemaVersion"),
        (json.dumps({"schemaVersion": 1, "objects": {"X": {"objectId": "X"}}}), "缺少字段"),
        (json.dumps({"schemaVersion": 1, "objects": {"X": {"objectId": "Y", "name": "n",
                                                           "monitoringParameters": {"a": {"value": 1}},
                                                           "resourceVersion": 1}}}),
         "objectId 字段与键不一致"),
    ],
)
def test_unreadable_or_unknown_schema_store_refuses_startup(tmp_path, content, fragment):
    (tmp_path / "store.json").write_text(content, encoding="utf-8")
    with pytest.raises(StoreStartupError) as exc_info:
        VersionStore(tmp_path)
    assert str(tmp_path / "store.json") in str(exc_info.value)
    assert fragment in exc_info.value.reason


def test_server_process_exits_nonzero_and_names_file_for_corrupt_store(tmp_path):
    store_file = tmp_path / "store.json"
    store_file.write_text("{not valid json", encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(PROJECT_ROOT / "app.py"), "--data-dir", str(tmp_path), "--port", "0"],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 2
    combined = result.stderr + result.stdout
    assert str(store_file) in combined
    assert "JSON 语法损坏" in combined
    # 拒绝启动时不得留下服务进程（main 返回 2，app.py SystemExit）


def test_server_process_exits_nonzero_for_unknown_schema(tmp_path):
    store_file = tmp_path / "store.json"
    store_file.write_text(json.dumps({"schemaVersion": "v2", "objects": {}}), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(PROJECT_ROOT / "app.py"), "--data-dir", str(tmp_path), "--port", "0"],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 2
    assert str(store_file) in (result.stderr + result.stdout)
    assert "未知 schema 版本" in result.stderr
