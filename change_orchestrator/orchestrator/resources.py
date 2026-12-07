"""共享资源清单解析与重叠键。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class ResourceInfo:
    resource_id: str
    kind: str = "shared"          # config_namespace / database / message_topic / ...
    ref: str = ""                # 稳定资源引用，如 config-center/namespace/trade-core
    namespace: str = ""          # 配置中心命名空间等逻辑命名键
    owner_team: str = ""
    shared: bool = True
    source: str = ""


class ResourceRegistry:
    def __init__(self, doc: dict[str, Any], source_file: str = "resources.json"):
        self.source_file = source_file
        self.resources: dict[str, ResourceInfo] = {}
        self._parse(doc)

    def _parse(self, doc: dict[str, Any]) -> None:
        items = doc.get("resources", []) or []
        for idx, item in enumerate(items):
            if isinstance(item, str):
                rid = item
                info = ResourceInfo(rid, source=f"{self.source_file}:resources[{idx}]")
            else:
                rid = str(item.get("resource_id") or item.get("id") or "").strip()
                if not rid:
                    continue
                namespace = str(
                    item.get("namespace") or item.get("namespace_key") or ""
                ).strip()
                ref = str(item.get("ref") or item.get("uri") or item.get("name") or "")
                if not namespace and ref.startswith("config-center/namespace/"):
                    namespace = ref.split("config-center/namespace/", 1)[1]
                info = ResourceInfo(
                    resource_id=rid,
                    kind=str(item.get("kind", "shared")),
                    ref=ref,
                    namespace=namespace,
                    owner_team=str(item.get("owner_team", item.get("owner", ""))),
                    shared=bool(item.get("shared", True)),
                    source=f"{self.source_file}:resources[{idx}].resource_id",
                )
            self.resources[rid] = info

    def overlap_keys(self, declared_a: list[str], declared_b: list[str]) -> list[dict[str, Any]]:
        """返回两个变更声明资源的重叠证据条目。

        匹配规则：
        1. 声明的 resource_id 直接相同；
        2. 资源登记中 kind=config_namespace 的逻辑 namespace 相同
           （复盘案例中“同一配置中心命名空间”的归因通道）。
        未登记的资源 id 仍按原始声明 id 判重叠，保证不漏检。
        """
        evidence: list[dict[str, Any]] = []
        set_a, set_b = set(declared_a), set(declared_b)
        for rid in sorted(set_a & set_b):
            info = self.resources.get(rid)
            evidence.append({
                "matched_by": "resource_id",
                "resource_id": rid,
                "kind": info.kind if info else "undeclared_in_registry",
                "ref": info.ref if info else "",
                "namespace": info.namespace if info else "",
                "registry_source": info.source if info else "",
            })

        # 逻辑命名空间别名匹配（仅对登记资源）
        ns_map_a: dict[str, list[str]] = {}
        ns_map_b: dict[str, list[str]] = {}
        for rid in set_a:
            info = self.resources.get(rid)
            if info and info.namespace:
                ns_map_a.setdefault(info.namespace, []).append(rid)
        for rid in set_b:
            info = self.resources.get(rid)
            if info and info.namespace:
                ns_map_b.setdefault(info.namespace, []).append(rid)
        for namespace in sorted(set(ns_map_a) & set(ns_map_b)):
            ids_a = ns_map_a[namespace]
            ids_b = ns_map_b[namespace]
            if any(a == b for a in ids_a for b in ids_b):
                continue  # 已由 resource_id 直接命中
            evidence.append({
                "matched_by": "namespace",
                "resource_id": sorted(set(ids_a + ids_b))[0],
                "namespace": namespace,
                "kind": "config_namespace",
                "declared_on_a": sorted(ids_a),
                "declared_on_b": sorted(ids_b),
            })
        return evidence

    def to_dict(self) -> dict[str, Any]:
        return {"resources": [r.__dict__ for r in self.resources.values()]}
