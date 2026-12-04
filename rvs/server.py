"""Flask 应用与 HTTP 路由：导入、版本化更新、审计、诊断与诊断页面。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from flask import Flask, jsonify, request

from .dashboard import DASHBOARD_HTML
from .paths import resolve_data_dir, resolve_host, resolve_port
from .schema import (
    ConfigValidationError,
    ManifestValidationError,
    is_positive_int,
    validate_manifest_document,
)
from .store import (
    ObjectAlreadyExists,
    ObjectNotFound,
    StoreStartupError,
    StoreWriteError,
    VersionStore,
    now_iso,
)


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, **extra: Any):
        self.status = status
        self.code = code
        self.message = message
        self.extra = extra
        super().__init__(message)


def _error_payload(error: ApiError) -> dict[str, Any]:
    payload: dict[str, Any] = {"code": error.code, "message": error.message}
    payload.update(error.extra)
    return {"ok": False, "error": payload}


def create_app(data_dir: str | Path | None = None, store: VersionStore | None = None) -> Flask:
    app = Flask(__name__)
    app.json.ensure_ascii = False
    if store is None:
        store = VersionStore(resolve_data_dir(data_dir))
    app.extensions["rvs_store"] = store

    # ------------------------------------------------------------ 诊断页面
    @app.get("/")
    def dashboard() -> Any:
        return DASHBOARD_HTML, 200, {"Content-Type": "text/html; charset=utf-8"}

    @app.get("/diagnostics")
    def dashboard_alias() -> Any:
        return DASHBOARD_HTML, 200, {"Content-Type": "text/html; charset=utf-8"}

    # ------------------------------------------------------------ 健康检查
    @app.get("/api/health")
    def health() -> Any:
        return jsonify(
            {
                "ok": True,
                "status": "ok",
                "service": "resource-version-store",
                "schemaVersion": store.schema_version,
                "objectCount": len(store.list_objects()),
                "time": now_iso(),
            }
        )

    # ------------------------------------------------------------ 清单导入
    def _load_import_document() -> Any:
        upload = request.files.get("file")
        if upload is not None:
            try:
                return json.loads(upload.read().decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ApiError(400, "INVALID_MANIFEST_JSON", f"上传的清单文件不是合法 JSON: {exc}") from exc
        body = request.get_json(silent=True)
        if body is not None:
            return body
        raw = request.get_data(as_text=True)
        if not raw.strip():
            raise ApiError(
                400,
                "EMPTY_BODY",
                "导入请求体为空：请提交 JSON 清单（application/json）或 multipart 文件字段 file",
            )
        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ApiError(400, "INVALID_MANIFEST_JSON", f"清单不是合法 JSON: {exc}") from exc

    @app.post("/api/import")
    def import_manifest() -> Any:
        document = _load_import_document()
        try:
            normalized = validate_manifest_document(document)
        except ManifestValidationError as exc:
            return (
                jsonify(
                    {
                        "ok": False,
                        "error": {
                            "code": "MANIFEST_VALIDATION_FAILED",
                            "message": "整批导入被拒绝：清单存在校验错误，未建立任何对象基线",
                            "errors": exc.errors,
                        },
                    }
                ),
                400,
            )

        batch_id = f"IMPORT-{now_iso().replace(':', '').replace('-', '')}"
        try:
            baselines = store.import_manifest(normalized, batch_id=batch_id)
        except ObjectAlreadyExists as exc:
            return (
                jsonify(
                    {
                        "ok": False,
                        "error": {
                            "code": "OBJECT_ALREADY_EXISTS",
                            "message": f"对象 {exc.object_id} 已存在于存储中；请使用更新接口或清空数据目录后重新导入",
                            "objectId": exc.object_id,
                        },
                    }
                ),
                409,
            )
        except StoreWriteError as exc:
            return (
                jsonify(
                    {
                        "ok": False,
                        "error": {"code": "STORE_WRITE_FAILED", "message": str(exc), "path": exc.path},
                    }
                ),
                500,
            )
        return jsonify(
            {
                "ok": True,
                "code": "MANIFEST_IMPORTED",
                "batchId": batch_id,
                "importedCount": len(baselines),
                "imported": baselines,
            }
        ), 201

    # ------------------------------------------------------------ 对象查询
    @app.get("/api/objects")
    def list_objects() -> Any:
        return jsonify({"ok": True, "objects": store.list_objects()})

    @app.get("/api/objects/<object_id>")
    def get_object(object_id: str) -> Any:
        record = store.get_object(object_id)
        from .schema import config_summary

        return jsonify({**record, "summary": config_summary(record), "ok": True})

    @app.get("/api/objects/<object_id>/audits")
    def object_audits(object_id: str) -> Any:
        store.get_object(object_id)  # 404 if missing
        audits = store.get_audits(object_id)
        return jsonify({"ok": True, "objectId": object_id, "count": len(audits), "audits": audits})

    @app.get("/api/objects/<object_id>/decisions")
    def object_decisions(object_id: str) -> Any:
        store.get_object(object_id)
        decisions = store.get_decisions(object_id)
        return jsonify({"ok": True, "objectId": object_id, "count": len(decisions), "decisions": decisions})

    # ------------------------------------------------------------ 更新裁决
    def _parse_update_body() -> dict[str, Any]:
        body = request.get_json(silent=True)
        if body is None:
            raw = request.get_data(as_text=True)
            if raw.strip():
                try:
                    body = json.loads(raw)
                except json.JSONDecodeError as exc:
                    raise ApiError(400, "INVALID_JSON", f"请求体不是合法 JSON: {exc}") from exc
        if not isinstance(body, dict):
            raise ApiError(400, "INVALID_JSON", "更新请求体必须是 JSON 对象")
        return body

    def _terminal_id(body: dict[str, Any]) -> str:
        for key in ("terminalId", "terminal_id", "terminal", "clientId", "sourceTerminal"):
            value = body.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        return "unknown-terminal"

    def _handle_update(object_id: str | None) -> Any:
        body = _parse_update_body()
        if object_id is None:
            object_id = body.get("objectId") or body.get("object_id") or body.get("id")
        if not isinstance(object_id, str) or not object_id.strip():
            raise ApiError(
                400,
                "MISSING_OBJECT_ID",
                "更新请求必须在路径或请求体中提供 objectId",
            )
        object_id = object_id.strip()
        terminal_id = _terminal_id(body)

        if "resourceVersion" not in body:
            decision = store.record_invalid_attempt(
                object_id, None, terminal_id, "请求缺少 resourceVersion 字段，无法进行版本比对"
            )
            raise ApiError(
                400,
                "MISSING_RESOURCE_VERSION",
                "请求缺少 resourceVersion 字段；更新必须携带客户端手中的当前版本号",
                field="resourceVersion",
                recordedDecisionId=decision["decisionId"] if decision else None,
            )

        submitted_version = body["resourceVersion"]
        if not is_positive_int(submitted_version):
            decision = store.record_invalid_attempt(
                object_id,
                submitted_version,
                terminal_id,
                f"resourceVersion 类型/取值非法: {submitted_version!r}（必须是正整数，布尔值除外）",
            )
            raise ApiError(
                400,
                "INVALID_RESOURCE_VERSION",
                "resourceVersion 必须是正整数；不得为字符串、小数、null 或布尔值，服务不会静默当作无冲突处理",
                field="resourceVersion",
                value=submitted_version,
                recordedDecisionId=decision["decisionId"] if decision else None,
            )

        config_payload = body.get("config", body.get("content"))
        if config_payload is None:
            raise ApiError(400, "MISSING_CONFIG", "更新请求缺少 config（或 content）配置内容")

        try:
            result = store.apply_update(object_id, submitted_version, terminal_id, config_payload)
        except ObjectNotFound as exc:
            raise ApiError(404, "OBJECT_NOT_FOUND", str(exc), objectId=object_id) from exc
        except ConfigValidationError as exc:
            raise ApiError(400, "INVALID_CONFIG", str(exc), field="config") from exc
        except StoreWriteError as exc:
            raise ApiError(
                500,
                "STORE_WRITE_FAILED",
                "存储文件写回失败，本次修改已放弃，对象仍停留在旧版本",
                path=exc.path,
            ) from exc

        if result["outcome"] == "conflict":
            decision = result["decision"]
            return (
                jsonify(
                    {
                        "ok": False,
                        "code": "VERSION_CONFLICT",
                        "businessCode": "RESOURCE_VERSION_CONFLICT",
                        "objectId": object_id,
                        "submittedVersion": result["submittedVersion"],
                        "currentVersion": result["currentVersion"],
                        "auditId": decision["auditId"],
                        "decisionId": decision["decisionId"],
                        "terminalId": decision["terminalId"],
                        "timestamp": decision["timestamp"],
                        "message": decision["reason"],
                        "error": {
                            "code": "VERSION_CONFLICT",
                            "businessCode": "RESOURCE_VERSION_CONFLICT",
                            "message": decision["reason"],
                            "objectId": object_id,
                            "submittedVersion": result["submittedVersion"],
                            "currentVersion": result["currentVersion"],
                            "auditId": decision["auditId"],
                            "decisionId": decision["decisionId"],
                            "terminalId": decision["terminalId"],
                            "timestamp": decision["timestamp"],
                        },
                    }
                ),
                409,
            )

        decision = result["decision"]
        return jsonify(
            {
                "ok": True,
                "code": "UPDATE_ACCEPTED",
                "decisionId": decision["decisionId"],
                "objectId": object_id,
                "resourceVersion": result["newVersion"],
                "newResourceVersion": result["newVersion"],
                "previousVersion": result["previousVersion"],
                "submittedVersion": submitted_version,
                "terminalId": terminal_id,
                "timestamp": decision["timestamp"],
                "summary": result["summary"],
                "object": result["object"],
                "message": "版本匹配，更新已原子写入并递增 resourceVersion",
            }
        ), 200

    @app.post("/api/objects/<object_id>/updates")
    def update_object(object_id: str) -> Any:
        return _handle_update(object_id)

    @app.put("/api/objects/<object_id>/config")
    def update_object_config(object_id: str) -> Any:
        return _handle_update(object_id)

    @app.post("/api/updates")
    def update_by_body() -> Any:
        return _handle_update(None)

    # ------------------------------------------------------------ 审计与诊断
    @app.get("/api/audits")
    def audits() -> Any:
        object_id = request.args.get("objectId") or request.args.get("object_id")
        if object_id:
            store.get_object(object_id)
        items = store.get_audits(object_id)
        return jsonify({"ok": True, "count": len(items), "audits": items})

    @app.get("/api/diagnostics")
    def diagnostics() -> Any:
        return jsonify(store.diagnostics())

    @app.get("/api/diagnostics/<object_id>")
    def diagnostics_object(object_id: str) -> Any:
        return jsonify(store.diagnostics(object_id))

    # ------------------------------------------------------------ 错误处理
    @app.errorhandler(ApiError)
    def handle_api_error(exc: ApiError) -> Any:
        return jsonify(_error_payload(exc)), exc.status

    @app.errorhandler(ObjectNotFound)
    def handle_not_found(exc: ObjectNotFound) -> Any:
        return jsonify(_error_payload(ApiError(404, "OBJECT_NOT_FOUND", str(exc), objectId=exc.object_id))), 404

    @app.errorhandler(404)
    def handle_http_404(exc: Any) -> Any:
        if request.path.startswith("/api/"):
            return jsonify({"ok": False, "error": {"code": "NOT_FOUND", "message": f"接口不存在: {request.path}"}}), 404
        return DASHBOARD_HTML, 404, {"Content-Type": "text/html; charset=utf-8"}

    @app.errorhandler(405)
    def handle_405(exc: Any) -> Any:
        return jsonify({"ok": False, "error": {"code": "METHOD_NOT_ALLOWED", "message": str(exc)}}), 405

    @app.errorhandler(Exception)
    def handle_unexpected(exc: Exception) -> Any:
        app.logger.exception("未处理异常: %s", exc)
        return jsonify(
            {"ok": False, "error": {"code": "INTERNAL_ERROR", "message": f"服务内部错误: {exc}"}}
        ), 500

    return app


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rvs-server",
        description="水轮机监测配置资源版本存储服务（本地回环固定端口）",
    )
    parser.add_argument("--host", default=None, help="监听地址（默认 127.0.0.1，或 RVS_HOST）")
    parser.add_argument("--port", type=int, default=None, help="监听端口（默认 8765，或 RVS_PORT）")
    parser.add_argument("--data-dir", default=None, help="数据目录（默认项目 data/，或 RVS_DATA_DIR）")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    data_dir = resolve_data_dir(args.data_dir)
    try:
        store = VersionStore(data_dir)
    except StoreStartupError as exc:
        print(f"[FATAL] 服务拒绝启动：{exc}", file=sys.stderr)
        print(
            f"[FATAL] 请检查存储文件 {exc.path}（损坏或 schema 版本未知）；"
            "服务未加载任何部分数据，修复或移除该文件后再启动。",
            file=sys.stderr,
        )
        return 2

    app = create_app(store=store)
    host = resolve_host(args.host)
    port = resolve_port(args.port)
    print(
        f"[rvs] 资源版本存储服务启动: http://{host}:{port}  "
        f"(data_dir={data_dir}, schemaVersion={store.schema_version}, "
        f"objects={len(store.list_objects())})",
        flush=True,
    )
    app.run(host=host, port=port, threaded=True, debug=False, use_reloader=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
