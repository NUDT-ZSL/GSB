from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent.parent
APP_CONFIG = ROOT / "config" / "app.json"
TOPOLOGY_CONFIG = ROOT / "config" / "topology.json"
ROUTING_CONFIG = ROOT / "config" / "routing_rules.json"


class ConfigValidationError(ValueError):
    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("配置校验失败:\n" + "\n".join(f"- {item}" for item in errors))


@dataclass(frozen=True)
class DatabaseRoute:
    name: str
    role: str
    path: Path
    table: str
    rule_id: str

    @property
    def is_shadow(self) -> bool:
        return self.role == "shadow"


class AppConfig:
    def __init__(
        self,
        root: Path,
        app: dict[str, Any],
        topology: dict[str, Any],
        routing: dict[str, Any],
    ) -> None:
        self.root = root
        self.app = app
        self.topology = topology
        self.routing = routing
        self.host: str = app["host"]
        self.ledger_path = self.resolve(app["ledger_path"])
        self.reports_dir = self.resolve(app["reports_dir"])
        self.startup_errors: list[str] = []
        from .ledger import Ledger

        self.ledger = Ledger(self.ledger_path)

    def resolve(self, value: str | Path) -> Path:
        path = Path(value)
        return path if path.is_absolute() else (self.root / path)

    @property
    def services(self) -> dict[str, Any]:
        return self.topology["services"]

    @property
    def entry_service(self) -> str:
        return self.topology["entry"]

    def service_url(self, name: str) -> str:
        service = self.services[name]
        return f"http://{self.host}:{int(service['port'])}"

    def database_path(self, name: str) -> Path:
        return self.resolve(self.app["databases"][name]["path"])

    def database_role(self, name: str) -> str:
        return str(self.app["databases"][name]["role"])

    def database_for_role(self, role: str) -> str:
        for name, value in self.app["databases"].items():
            if value.get("role") == role:
                return name
        raise KeyError(f"未配置角色为 {role!r} 的数据库")

    def downstream(self, service: str) -> list[str]:
        return list(self.services[service].get("downstream", []))

    def chain_from_entry(self) -> list[str]:
        chain: list[str] = []
        current: str | None = self.entry_service
        seen: set[str] = set()
        while current:
            if current in seen:
                raise ConfigValidationError([f"topology.json: 服务依赖存在环: {current}"])
            if current not in self.services:
                raise ConfigValidationError([f"topology.json: 依赖引用未知服务: {current}"])
            chain.append(current)
            seen.add(current)
            downstream = self.downstream(current)
            if len(downstream) > 1:
                raise ConfigValidationError(
                    [f"topology.json: 服务 {current} 配置了多个下游，当前链路要求线性调用顺序"]
                )
            current = downstream[0] if downstream else None
        return chain

    def ledger_events(self, event_type: str | None = None) -> list[dict[str, Any]]:
        return self.ledger.events(event_type)


def _load_json(path: Path) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as handle:
            value = json.load(handle)
    except FileNotFoundError as exc:
        raise ConfigValidationError([f"{path}: 文件不存在"]) from exc
    except json.JSONDecodeError as exc:
        raise ConfigValidationError(
            [f"{path}:{exc.lineno}:{exc.colno}: JSON 解析失败: {exc.msg}"]
        ) from exc
    if not isinstance(value, dict):
        raise ConfigValidationError([f"{path}: 根节点必须是对象"])
    return value


def load_config(root: str | Path | None = None) -> AppConfig:
    base = Path(root).resolve() if root else ROOT
    app_path = base / "config" / "app.json"
    topology_path = base / "config" / "topology.json"
    routing_path = base / "config" / "routing_rules.json"
    config = AppConfig(
        base,
        _load_json(app_path),
        _load_json(topology_path),
        _load_json(routing_path),
    )
    errors = validate_structure(config)
    if errors:
        raise ConfigValidationError(errors)
    return config


def validate_structure(config: AppConfig) -> list[str]:
    errors: list[str] = []
    app = config.app
    topology = config.topology

    if app.get("protocol_version") != 1:
        errors.append("config/app.json: protocol_version 必须为 1")
    if not isinstance(app.get("host"), str) or not app.get("host"):
        errors.append("config/app.json: host 必须是非空字符串")
    if not isinstance(app.get("ledger_path"), str):
        errors.append("config/app.json: ledger_path 必须是字符串")
    if not isinstance(app.get("reports_dir"), str):
        errors.append("config/app.json: reports_dir 必须是字符串")

    databases = app.get("databases")
    if not isinstance(databases, dict) or "production" not in databases or "shadow" not in databases:
        errors.append("config/app.json: databases 必须同时包含 production 与 shadow")
    else:
        roles: dict[str, str] = {}
        paths: dict[str, str] = {}
        for name, value in databases.items():
            if not isinstance(value, dict):
                errors.append(f"config/app.json: databases.{name} 必须是对象")
                continue
            role = value.get("role")
            path = value.get("path")
            if role not in {"production", "shadow"}:
                errors.append(
                    f"config/app.json: databases.{name}.role 必须是 production 或 shadow"
                )
            if not isinstance(path, str) or not path:
                errors.append(f"config/app.json: databases.{name}.path 必须是非空字符串")
                continue
            if role in roles:
                errors.append(
                    f"config/app.json: 数据库角色 {role} 重复定义于 {roles[role]} 与 {name}"
                )
            roles[str(role)] = name
            if path in paths:
                errors.append(
                    f"config/app.json: 数据库 {paths[path]} 与 {name} 指向同一物理文件 {path}"
                )
            paths[path] = name

    known_tables = app.get("known_tables")
    if not isinstance(known_tables, list) or not all(
        isinstance(item, str) and item for item in known_tables
    ):
        errors.append("config/app.json: known_tables 必须是非空表名数组")
    table_writers = app.get("table_writers")
    if not isinstance(table_writers, dict):
        errors.append("config/app.json: table_writers 必须是对象")
    elif isinstance(known_tables, list):
        for table in known_tables:
            if table not in table_writers:
                errors.append(f"config/app.json: table_writers 缺少表 {table} 的写入服务")

    stress = app.get("stress")
    if not isinstance(stress, dict):
        errors.append("config/app.json: stress 必须是对象")
    else:
        for key in (
            "secret",
            "id_prefix",
            "header_batch",
            "header_id",
            "header_seq",
            "header_expected",
            "header_load_test",
            "header_business_id",
            "batch_pattern",
        ):
            if not isinstance(stress.get(key), str) or not stress.get(key):
                errors.append(f"config/app.json: stress.{key} 必须是非空字符串")
        try:
            re.compile(str(stress.get("batch_pattern", "")))
        except re.error as exc:
            errors.append(f"config/app.json: stress.batch_pattern 非法正则: {exc}")

    services = topology.get("services")
    if not isinstance(services, dict) or not services:
        errors.append("config/topology.json: services 必须是非空对象")
        return errors

    entry = topology.get("entry")
    if entry not in services:
        errors.append(f"config/topology.json: entry {entry!r} 不是已知服务")

    ports: dict[int, str] = {}
    for name, service in services.items():
        if not isinstance(service, dict):
            errors.append(f"config/topology.json: services.{name} 必须是对象")
            continue
        port = service.get("port")
        if not isinstance(port, int) or not 1 <= port <= 65535:
            errors.append(f"config/topology.json: services.{name}.port 必须是 1..65535")
        elif port in ports:
            errors.append(
                f"config/topology.json: 服务 {ports[port]} 与 {name} 使用重复端口 {port}"
            )
        else:
            ports[port] = name
        downstream = service.get("downstream")
        if not isinstance(downstream, list) or not all(isinstance(item, str) for item in downstream):
            errors.append(
                f"config/topology.json: services.{name}.downstream 必须是服务名数组"
            )
        else:
            for target in downstream:
                if target not in services:
                    errors.append(
                        f"config/topology.json: services.{name}.downstream 引用未知服务 {target}"
                    )
                if target == name:
                    errors.append(f"config/topology.json: services.{name} 不能调用自己")
        timeout = service.get("timeout_seconds")
        if not isinstance(timeout, (int, float)) or timeout <= 0:
            errors.append(
                f"config/topology.json: services.{name}.timeout_seconds 必须为正数"
            )

    if not errors:
        try:
            chain = config.chain_from_entry()
            if len(chain) != len(services):
                unreachable = sorted(set(services) - set(chain))
                errors.append(
                    f"config/topology.json: 下列服务不在入口调用链上: {', '.join(unreachable)}"
                )
        except ConfigValidationError as exc:
            errors.extend(exc.errors)

    rules = config.routing.get("rules")
    if not isinstance(rules, list) or not rules:
        errors.append("config/routing_rules.json: rules 必须是非空数组")
        return errors

    seen_ids: set[str] = set()
    match_ops = {"eq", "neq", "in", "exists", "regex"}
    allowed_match_fields = {
        "service",
        "operation",
        "request.is_stress",
        "request.stress_id",
        "request.has_stress_id",
        "request.stress_id_valid",
        "request.stress_expected",
        "request.batch_id",
        "request.request_seq",
        "request.business_request_id",
    }
    for index, rule in enumerate(rules):
        location = f"config/routing_rules.json: rules[{index}]"
        if not isinstance(rule, dict):
            errors.append(f"{location}: 规则必须是对象")
            continue
        rule_id = rule.get("id")
        if not isinstance(rule_id, str) or not rule_id:
            errors.append(f"{location}.id 必须是非空字符串")
            continue
        if rule_id in seen_ids:
            errors.append(f"{location}: 规则 id {rule_id!r} 重复")
        seen_ids.add(rule_id)
        location = f"config/routing_rules.json: 规则 {rule_id}"
        service = rule.get("service")
        if service not in services:
            errors.append(f"{location}: service {service!r} 不是已声明服务")
        if rule.get("operation") not in {"read", "write"}:
            errors.append(f"{location}: operation 必须是 read 或 write")
        priority = rule.get("priority")
        if not isinstance(priority, int):
            errors.append(f"{location}: priority 必须是整数")
        match = rule.get("match")
        if not isinstance(match, dict):
            errors.append(f"{location}: match 必须是对象")
        else:
            groups = [key for key in ("all", "any") if key in match]
            if len(groups) != 1:
                errors.append(f"{location}: match 必须且只能包含 all 或 any")
            else:
                conditions = match[groups[0]]
                if not isinstance(conditions, list) or not conditions:
                    errors.append(f"{location}: match.{groups[0]} 必须是非空数组")
                else:
                    for cond_index, condition in enumerate(conditions):
                        cond_location = f"{location}: match.{groups[0]}[{cond_index}]"
                        if not isinstance(condition, dict):
                            errors.append(f"{cond_location} 必须是对象")
                            continue
                        if not isinstance(condition.get("field"), str) or not condition.get("field"):
                            errors.append(f"{cond_location}.field 必须是非空字符串")
                        elif condition.get("field") not in allowed_match_fields:
                            errors.append(
                                f"{cond_location}.field {condition.get('field')!r} 不是可匹配字段，"
                                f"允许值: {sorted(allowed_match_fields)}"
                            )
                        if condition.get("op") not in match_ops:
                            errors.append(
                                f"{cond_location}.op 必须是 {sorted(match_ops)} 之一"
                            )
                        if condition.get("op") not in {"exists"} and "value" not in condition:
                            errors.append(f"{cond_location}.value 缺失")
                        if condition.get("op") == "regex":
                            try:
                                re.compile(str(condition.get("value", "")))
                            except re.error as exc:
                                errors.append(f"{cond_location}.value 正则非法: {exc}")
        target = rule.get("target")
        if not isinstance(target, dict):
            errors.append(f"{location}: target 必须是对象")
        else:
            database = target.get("database")
            table = target.get("table")
            if database not in databases:
                errors.append(f"{location}: target.database {database!r} 未在 app.json 中声明")
            if not isinstance(table, str) or not table:
                errors.append(f"{location}: target.table 必须是非空字符串")
            elif isinstance(known_tables, list) and table not in known_tables:
                errors.append(f"{location}: target.table {table!r} 不在 known_tables 中")

    return errors


def validate_environment(config: AppConfig) -> list[str]:
    errors: list[str] = []
    app = config.app
    for name, database in app["databases"].items():
        path = config.database_path(name)
        if not path.exists():
            errors.append(f"config/app.json: 数据库 {name} 文件不存在: {path}")
            continue
        if not path.is_file():
            errors.append(f"config/app.json: 数据库 {name} 路径不是文件: {path}")

    if errors:
        return errors

    table_schemas: dict[tuple[str, str], list[tuple[str, str, int, Any, Any]]] = {}
    for name in app["databases"]:
        path = config.database_path(name)
        try:
            connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            try:
                rows = connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
                ).fetchall()
                existing_tables = {row[0] for row in rows}
                for table in app["known_tables"]:
                    if table not in existing_tables:
                        errors.append(
                            f"config/app.json: 数据库 {name} ({path}) 缺少表 {table}"
                        )
                        continue
                    columns = connection.execute(f'PRAGMA table_info("{table}")').fetchall()
                    table_schemas[(name, table)] = [
                        (row[1], row[2], row[3], row[4], row[5]) for row in columns
                    ]
            finally:
                connection.close()
        except sqlite3.Error as exc:
            errors.append(f"config/app.json: 数据库 {name} ({path}) 无法读取: {exc}")

    for table in app["known_tables"]:
        production = table_schemas.get(("production", table))
        shadow = table_schemas.get(("shadow", table))
        if production is not None and shadow is not None and production != shadow:
            errors.append(
                f"db/schema.sql: 表 {table} 在生产库与影子库结构不一致"
            )

    for index, rule in enumerate(config.routing["rules"]):
        rule_id = rule.get("id", f"rules[{index}]")
        target = rule.get("target")
        if not isinstance(target, dict):
            continue
        database = target.get("database")
        table = target.get("table")
        if database not in app["databases"] or not isinstance(table, str):
            continue
        path = config.database_path(database)
        if not path.exists():
            continue
        try:
            connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            try:
                found = connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
                    (table,),
                ).fetchone()
            finally:
                connection.close()
            if not found:
                errors.append(
                    f"config/routing_rules.json: 规则 {rule_id}: 目标表 {table!r} "
                    f"在数据库 {database} ({path}) 中不存在"
                )
        except sqlite3.Error as exc:
            errors.append(
                f"config/routing_rules.json: 规则 {rule_id}: 无法校验目标表 {table!r}: {exc}"
            )
    return errors


def validate_for_startup(config: AppConfig) -> None:
    errors = validate_structure(config)
    if not errors:
        errors = validate_environment(config)
    if errors:
        raise ConfigValidationError(errors)
