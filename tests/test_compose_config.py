"""docker-compose.yml 的静态守卫。

这些断言不需要 Docker，因此能在 CI 的 python job 里跑；它们正好覆盖
2026-12 审计发现的问题：重复 key（compose 直接解析失败）、缺密码导致
Postgres 起不来、密钥沿用 dev 默认值、以及"起了但没就绪"的假阳性。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ROOT / "docker-compose.yml"
ENV_EXAMPLE = ROOT / ".env.example"

SECRET_KEYS = ("GATEWAY_API_KEY", "POSTGRES_PASSWORD", "AUTH_JWT_SECRET")


class _StrictLoader(yaml.SafeLoader):
    """SafeLoader 默认静默接受重复 key，这里改成报错。"""

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
        seen: set[Any] = set()
        for key_node, _value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if key in seen:
                raise ValueError(f"重复的 YAML key: {key!r} (line {key_node.start_mark.line + 1})")
            seen.add(key)
        return super().construct_mapping(node, deep=deep)


def _load() -> dict[str, Any]:
    return yaml.load(COMPOSE.read_text(encoding="utf-8"), Loader=_StrictLoader)


def test_compose_parses_without_duplicate_keys() -> None:
    services = _load()["services"]
    assert services, "compose 至少要有一个 service"


def test_postgres_has_password() -> None:
    postgres = _load()["services"]["rag-postgres"]["environment"]
    assert "POSTGRES_PASSWORD" in postgres, "缺密码时 pgvector 镜像会拒绝初始化"
    assert "${POSTGRES_PASSWORD:?" in str(postgres["POSTGRES_PASSWORD"])


@pytest.mark.parametrize("key", SECRET_KEYS)
def test_secrets_have_no_dev_default(key: str) -> None:
    text = COMPOSE.read_text(encoding="utf-8")
    # 只允许 `${KEY:?...}`（缺失即失败），不允许 `${KEY:-some-default}` 或写死。
    assert re.search(rf"\$\{{{key}:\?", text), f"{key} 必须以 `${{{key}:?..}}` 形式强制要求"
    assert not re.search(rf"\$\{{{key}:-", text), f"{key} 不允许有默认值"


def test_services_wait_for_completed_migration() -> None:
    services = _load()["services"]
    assert "migrate" in services, "缺少一次性 migrate 服务：空库会让 /health 通过而 /v1/query 500"
    for name in ("query", "ingest", "eval", "auth"):
        depends = services[name]["depends_on"]
        assert depends["migrate"]["condition"] == "service_completed_successfully", name


def test_every_long_running_service_has_healthcheck() -> None:
    services = _load()["services"]
    for name, spec in services.items():
        if name.startswith("migrate"):
            continue  # 一次性任务（migrate / migrate-user），靠 service_completed_successfully 判定
        assert "healthcheck" in spec, f"{name} 缺 healthcheck：depends_on 会退化成「起了就算好」"


def test_services_block_on_healthy_dependencies() -> None:
    services = _load()["services"]
    for name, spec in services.items():
        for dep in spec.get("depends_on", {}) or {}:
            assert (
                "condition" in spec["depends_on"][dep]
            ), f"{name} -> {dep} 的 depends_on 没有 condition，只保证启动顺序"


def test_storage_is_shared_between_ingest_and_query() -> None:
    services = _load()["services"]
    query_mounts = services["query"].get("volumes") or []
    ingest_mounts = services["ingest"].get("volumes") or []
    assert any("/app/storage" in str(item) for item in query_mounts), (
        "query 没挂 storage，下载原文会 404"
    )
    assert any("/app/storage" in str(item) for item in ingest_mounts), (
        "ingest 没挂 storage，与 query 不是同一个目录"
    )


def test_caddy_is_opt_in() -> None:
    """caddy 绑 80/443，默认 up 时不应该抢端口。"""
    caddy = _load()["services"]["caddy"]
    assert "profiles" in caddy and "tls" in caddy["profiles"]


def test_env_example_leaves_secrets_blank() -> None:
    values = {}
    for line in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines():
        if not line or line.lstrip().startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip()
    for key in SECRET_KEYS:
        assert key in values, f".env.example 缺 {key}"
        assert values[key] == "", f".env.example 里 {key} 不应带可用默认值：{values[key]!r}"


@pytest.mark.parametrize("service", ["query", "ingest", "eval", "auth"])
def test_dockerfile_copies_migrations_before_install(service: str) -> None:
    """wheel 的 force-include 在构建期就取 migrations/，COPY 晚了会 FileNotFoundError。"""
    lines = (ROOT / "deploy" / f"Dockerfile.{service}").read_text(encoding="utf-8").splitlines()
    install_at = next(i for i, line in enumerate(lines) if line.startswith("RUN pip install"))
    copy_at = next(i for i, line in enumerate(lines) if line.startswith("COPY migrations"))

    assert copy_at < install_at, f"Dockerfile.{service} 必须在 pip install 之前 COPY migrations"
