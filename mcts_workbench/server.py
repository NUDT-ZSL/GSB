"""Local-only HTTP server for the offline review workbench."""

from __future__ import annotations

import json
import mimetypes
import re
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from .analysis import analyze_review_batch
from .engine import MAX_BUDGET, SearchConfig, run_search
from .models import InputError, load_game, parse_game
from .report import build_report

WEB_ROOT = Path(__file__).resolve().parent / "web"
MAX_REQUEST_BYTES = 4 * 1024 * 1024
SAFE_SAMPLE = re.compile(r"^[A-Za-z0-9_.-]+\.json$")


def _json_bytes(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )


def _sample_files(samples_dir: Path) -> list[Path]:
    if not samples_dir.exists():
        return []
    return sorted(
        (
            path
            for path in samples_dir.iterdir()
            if path.is_file() and path.suffix.lower() == ".json"
        ),
        key=lambda path: path.name,
    )


def _load_sample(samples_dir: Path, name: str):
    safe_name = Path(unquote(name)).name
    if not SAFE_SAMPLE.match(safe_name):
        raise InputError("样本文件名不合法")
    path = samples_dir / safe_name
    if not path.exists():
        raise InputError(f"样本不存在：{safe_name}")
    return load_game(path)


def _coerce_int(payload: dict[str, Any], key: str, default: int) -> int:
    value = payload.get(key, default)
    if isinstance(value, bool):
        raise InputError(f"{key} 必须是整数")
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise InputError(f"{key} 必须是整数") from exc
    if str(value).strip() not in {str(number), f"{number}.0"}:
        raise InputError(f"{key} 必须是整数")
    return number


def _coerce_float(payload: dict[str, Any], key: str, default: float) -> float:
    value = payload.get(key, default)
    if isinstance(value, bool):
        raise InputError(f"{key} 必须是数值")
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise InputError(f"{key} 必须是数值") from exc


def _budgets_from_payload(payload: dict[str, Any], budget: int) -> list[int]:
    raw = payload.get("budgets")
    if raw is None:
        values = [
            max(0, budget // 8),
            max(0, budget // 4),
            max(0, budget // 2),
            budget,
            min(MAX_BUDGET, budget * 2),
        ]
    else:
        if not isinstance(raw, list) or not raw:
            raise InputError("budgets 必须是非空数组")
        values = []
        for item in raw:
            if isinstance(item, bool):
                raise InputError("budgets 只能包含整数")
            try:
                values.append(int(item))
            except (TypeError, ValueError) as exc:
                raise InputError("budgets 只能包含整数") from exc
    values = sorted(set(values))
    if any(value < 0 or value > MAX_BUDGET for value in values):
        raise InputError(f"budgets 必须位于 [0, {MAX_BUDGET}]")
    return values


class WorkbenchHandler(BaseHTTPRequestHandler):
    server_version = "MCTSReview/1.0"
    samples_dir: Path = Path("samples")

    def _send_bytes(
        self,
        status: int,
        body: bytes,
        *,
        content_type: str,
        cache: bool = False,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Cache-Control", "public, max-age=60" if cache else "no-store"
        )
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        self._send_bytes(
            status,
            _json_bytes(payload),
            content_type="application/json; charset=utf-8",
        )

    def _send_error_json(self, status: int, message: str) -> None:
        self._send_json(
            status,
            {
                "ok": False,
                "error": message,
                "status": status,
            },
        )

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path == "/api/samples":
            samples = []
            for path in _sample_files(self.samples_dir):
                try:
                    game = load_game(path)
                    samples.append(
                        {
                            "file": path.name,
                            "game_id": game.game_id,
                            "title": game.title,
                            "candidate_count": len(game.candidates),
                        }
                    )
                except InputError as exc:
                    samples.append(
                        {
                            "file": path.name,
                            "error": str(exc),
                        }
                    )
            self._send_json(HTTPStatus.OK, {"ok": True, "samples": samples})
            return

        if parsed.path.startswith("/api/samples/"):
            name = parsed.path[len("/api/samples/") :]
            try:
                game = _load_sample(self.samples_dir, name)
            except InputError as exc:
                self._send_error_json(HTTPStatus.NOT_FOUND, str(exc))
                return
            self._send_json(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "file": Path(unquote(name)).name,
                    "game": game.to_public_dict(),
                },
            )
            return

        if parsed.path.startswith("/api/"):
            self._send_error_json(HTTPStatus.NOT_FOUND, "未知 API")
            return

        static_path = self._resolve_static(parsed.path)
        if static_path is None:
            self._send_error_json(HTTPStatus.NOT_FOUND, "页面不存在")
            return
        try:
            body = static_path.read_bytes()
        except OSError:
            self._send_error_json(HTTPStatus.NOT_FOUND, "页面不存在")
            return
        content_type, _ = mimetypes.guess_type(static_path.name)
        self._send_bytes(
            HTTPStatus.OK,
            body,
            content_type=(content_type or "application/octet-stream")
            + ("; charset=utf-8" if (content_type or "").startswith("text/") else ""),
            cache=static_path.suffix.lower() not in {".html"},
        )

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path not in {"/api/search", "/api/report"}:
            self._send_error_json(HTTPStatus.NOT_FOUND, "未知 API")
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_error_json(HTTPStatus.BAD_REQUEST, "Content-Length 不合法")
            return
        if length <= 0:
            self._send_error_json(HTTPStatus.BAD_REQUEST, "请求体为空")
            return
        if length > MAX_REQUEST_BYTES:
            self._send_error_json(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "请求体超过 4 MiB"
            )
            return
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(payload, dict):
                raise InputError("请求体必须是 JSON 对象")
            result, analysis, report = self._execute(payload)
        except (InputError, ValueError, RuntimeError) as exc:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(exc))
            return
        if parsed.path == "/api/report":
            self._send_json(
                HTTPStatus.OK,
                {"ok": True, "report": report},
            )
            return
        self._send_json(
            HTTPStatus.OK,
            {
                "ok": True,
                "result": result,
                "review_analysis": analysis,
                "report": report,
            },
        )

    def _execute(
        self, payload: dict[str, Any]
    ) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        if "game" in payload:
            game_raw = payload["game"]
            if not isinstance(game_raw, dict):
                raise InputError("game 必须是 JSON 对象")
            game = parse_game(game_raw, source_path="<browser-editor>")
        elif "sample" in payload:
            sample = payload["sample"]
            if not isinstance(sample, str):
                raise InputError("sample 必须是文件名")
            game = _load_sample(self.samples_dir, sample)
        else:
            raise InputError("请求必须提供 sample 或 game")

        budget = _coerce_int(payload, "budget", 256)
        max_children = _coerce_int(payload, "max_children", 4)
        seed = _coerce_int(payload, "seed", 20261201)
        repeats = _coerce_int(payload, "repeats", 3)
        if not 2 <= repeats <= 20:
            raise InputError("repeats 必须位于 [2, 20]")
        budgets = _budgets_from_payload(payload, budget)
        refine = bool(payload.get("refine", False))
        config = SearchConfig(
            budget=budget,
            max_children=max_children,
            seed=seed,
            c_puct=_coerce_float(payload, "c_puct", 1.35),
            rollout_noise=_coerce_float(payload, "rollout_noise", 0.06),
        )
        result = run_search(game, config)
        analysis = analyze_review_batch(
            game,
            config,
            repeats=repeats,
            budgets=budgets,
            refine=refine,
        )
        report = build_report(game, result, review_analysis=analysis)
        return result, analysis, report

    def _resolve_static(self, request_path: str) -> Path | None:
        relative = "index.html" if request_path in {"", "/"} else request_path.lstrip("/")
        candidate = (WEB_ROOT / unquote(relative)).resolve()
        try:
            candidate.relative_to(WEB_ROOT.resolve())
        except ValueError:
            return None
        if not candidate.is_file():
            return None
        return candidate

    def log_message(self, fmt: str, *args: Any) -> None:
        print(f"[workbench] {self.address_string()} {fmt % args}")


def make_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    samples_dir: str | Path = "samples",
) -> ThreadingHTTPServer:
    resolved_samples = Path(samples_dir).resolve()

    class BoundHandler(WorkbenchHandler):
        pass

    BoundHandler.samples_dir = resolved_samples
    server = ThreadingHTTPServer((host, port), BoundHandler)
    server.daemon_threads = True
    return server


def serve(
    host: str = "127.0.0.1",
    port: int = 8765,
    samples_dir: str | Path = "samples",
) -> None:
    server = make_server(host, port, samples_dir)
    actual_host, actual_port = server.server_address[:2]
    print(f"MCTS 复盘工作台已启动: http://{actual_host}:{actual_port}")
    print(f"样本目录: {Path(samples_dir).resolve()}")
    print("按 Ctrl+C 停止。")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n正在关闭工作台…")
    finally:
        server.server_close()
