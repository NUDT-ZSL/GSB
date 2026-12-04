"""固定种子的多版本工作负载清单确定性生成器。"""

from __future__ import annotations

import random
from pathlib import Path

import yaml

SEED = 20261205

CPU_POOL = ["100m", "250m", "500m", "1", "1500m", "2", "3500m", "4"]
MEMORY_POOL = ["128Mi", "256Mi", "512Mi", "1Gi", "1.5Gi", "2Gi", "4Gi", "7.5Gi"]
STORAGE_POOL = ["512Mi", "1Gi", "2Gi", "5Gi", "10Gi", "15Gi"]


def _requests(cpu: str | None = None, memory: str | None = None,
              storage: str | None = None) -> dict:
    payload: dict = {}
    if cpu is not None:
        payload["cpu"] = cpu
    if memory is not None:
        payload["memory"] = memory
    if storage is not None:
        payload["ephemeral-storage"] = storage
    return {"requests": payload}


def _container(name: str, resources: dict | None = None) -> dict:
    container = {"name": name, "image": f"registry.local/build/{name}:1.4.0"}
    if resources is not None:
        container["resources"] = resources
    return container


def _metadata(name: str, group: str | None = None) -> dict:
    labels = {"managed-by": "build-normalizer"}
    if group is not None:
        labels["build-equivalence-group"] = group
    return {"name": name, "labels": labels}


def _pod(name: str, containers: list[dict], group: str | None = None) -> dict:
    return {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": _metadata(name, group),
        "spec": {"containers": containers, "restartPolicy": "Never"},
    }


def _deployment(api_version: str, name: str, containers: list[dict],
                group: str | None = None) -> dict:
    return {
        "apiVersion": api_version,
        "kind": "Deployment",
        "metadata": _metadata(name, group),
        "spec": {"template": {"spec": {"containers": containers}}},
    }


def _cronjob(name: str, containers: list[dict], group: str | None = None) -> dict:
    return {
        "apiVersion": "batch/v1",
        "kind": "CronJob",
        "metadata": _metadata(name, group),
        "spec": {
            "schedule": "0 */6 * * *",
            "jobTemplate": {"spec": {"template": {"spec": {"containers": containers}}}},
        },
    }


def _curated_workloads() -> list[dict]:
    """手工构造的边界与异常案例，确定性且可逐条审计。"""
    return [
        _pod(
            "wl-baseline-pod",
            [_container("builder", _requests("2", "2Gi", "10Gi"))],
        ),
        _deployment(
            "apps/v1",
            "wl-mixed-units-deploy",
            [_container("compiler", _requests("1500m", "512Mi", "2Gi"))],
        ),
        _deployment(
            "apps/v1beta1",
            "wl-legacy-no-storage",
            [_container("legacy-builder", _requests("1", "1.5G", None))],
        ),
        _cronjob(
            "wl-decimal-cronjob",
            [_container("nightly", _requests("0.25", "250M", "512Mi"))],
        ),
        _pod(
            "wl-cpu-l1",
            [_container("task", _requests("6", "1Gi", "1Gi"))],
        ),
        _deployment(
            "apps/v1",
            "wl-mem-l2",
            [_container("heavy", _requests("1", "20Gi", "1Gi"))],
        ),
        _cronjob(
            "wl-storage-l3",
            [_container("packager", _requests("1", "1Gi", "100Gi"))],
        ),
        _pod(
            "wl-boundary-ok",
            [_container("at-limit", _requests("4", "8Gi", "20Gi"))],
        ),
        _deployment(
            "apps/v1",
            "wl-default-fields",
            [_container("minimal", _requests(None, None, None))],
        ),
        _pod(
            "wl-e-unit",
            [_container("broken-unit", _requests("500u", "1Gi", None))],
        ),
        _deployment(
            "apps/v1",
            "wl-e-invalid",
            [_container("broken-value", _requests("1", "not-a-size", None))],
        ),
        _cronjob(
            "wl-e-missing",
            [_container("no-resources", None)],
        ),
        _pod(
            "wl-equiv-a-pod",
            [_container("equiv", _requests("1500m", "1Gi", "2Gi"))],
            group="equiv-a",
        ),
        _deployment(
            "apps/v1",
            "wl-equiv-a-deploy",
            [_container("equiv", _requests("1.5", "1024Mi", "2048Mi"))],
            group="equiv-a",
        ),
        _deployment(
            "apps/v1beta1",
            "wl-equiv-b-legacy",
            [_container("equiv", _requests("1", "1Gi", None))],
            group="equiv-b",
        ),
        _deployment(
            "apps/v1",
            "wl-equiv-b-modern",
            [_container("equiv", _requests("1000m", "1Gi", "5Gi"))],
            group="equiv-b",
        ),
    ]


def _random_workloads(rng: random.Random, count: int = 4) -> list[dict]:
    """固定种子随机补充有效工作负载，保证覆盖随机排列的单位写法。"""
    templates = (
        lambda name, containers: _pod(name, containers),
        lambda name, containers: _deployment("apps/v1", name, containers),
        lambda name, containers: _deployment("apps/v1beta1", name, containers),
        lambda name, containers: _cronjob(name, containers),
    )
    created: list[dict] = []
    for index in range(count):
        cpu = rng.choice(CPU_POOL)
        memory = rng.choice(MEMORY_POOL)
        storage = rng.choice(STORAGE_POOL)
        containers = [_container(f"rnd-builder-{index}", _requests(cpu, memory, storage))]
        name = f"wl-random-{index:02d}"
        template = templates[rng.randrange(len(templates))]
        created.append(template(name, containers))
    return created


def generate_workloads(seed: int = SEED) -> list[dict]:
    """生成全部工作负载；同种子重复调用得到逐字节一致的结果。"""
    rng = random.Random(seed)
    workloads = _curated_workloads()
    workloads.extend(_random_workloads(rng))
    return workloads


def write_manifests(path: str | Path, seed: int = SEED) -> list[dict]:
    """以多文档 YAML 写入清单文件，输出顺序与键序完全确定。"""
    workloads = generate_workloads(seed)
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    chunks = [
        yaml.safe_dump(
            item,
            default_flow_style=False,
            sort_keys=True,
            allow_unicode=True,
            width=10000,
        )
        for item in workloads
    ]
    target.write_text("---\n" + "---\n".join(chunks), encoding="utf-8")
    return workloads
