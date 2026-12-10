"""初始化向导：答案解析、文件渲染、写盘保护、探测。"""

from __future__ import annotations

import os
from pathlib import Path

import httpx
import pytest
import respx

from tracerag.onboarding.answers import Answers, InitError, load_answers
from tracerag.onboarding.probe import probe_embedding
from tracerag.onboarding.render import (
    mask,
    render_all,
    render_config,
    render_env,
    render_override,
    write_all,
)


def _answers(**overrides: object) -> Answers:
    base: dict[str, object] = {
        "mode": "cloud",
        "provider": "siliconflow",
        "api_key": "sk-test",
        "embedding_dim": 4,
        "timezone": "UTC",
    }
    base.update(overrides)
    return Answers(**base).resolve()  # type: ignore[arg-type]


def test_answers_fill_defaults_from_preset() -> None:
    answers = _answers()
    assert answers.embedding_model == "Qwen/Qwen3-Embedding-0.6B"
    assert answers.api_base_url == "https://api.siliconflow.cn/v1"
    assert answers.query_prefix().startswith("Instruct:")


def test_local_mode_does_not_require_key() -> None:
    answers = _answers(mode="local", provider="openai_compatible", api_key="")
    assert answers.key_env() == ""
    assert answers.embedding_model == "bge-m3"


def test_cloud_mode_requires_key() -> None:
    with pytest.raises(InitError, match="API Key"):
        _answers(api_key="")


def test_load_answers_rejects_unknown_fields(tmp_path: Path) -> None:
    path = tmp_path / "answers.yaml"
    path.write_text("mode: cloud\nprovider: siliconflow\napi_key: k\nbogus: 1\n", encoding="utf-8")
    with pytest.raises(InitError, match="未知字段"):
        load_answers(path)


def test_render_env_has_key_and_compose_dsn() -> None:
    env = render_env(_answers())
    assert "SILICONFLOW_API_KEY=sk-test" in env
    assert "postgresql://rag:${POSTGRES_PASSWORD}@rag-postgres:5432/rag" in env
    assert "TRACERAG_MODELS__EMBEDDING__DIM=4" in env


def test_render_config_has_no_secret() -> None:
    config = render_config(_answers())
    assert "sk-test" not in config
    assert "api_key_env: \"SILICONFLOW_API_KEY\"" in config
    assert "dim: 4" in config
    assert "timezone: UTC" in config


def test_render_override_only_for_non_default_port() -> None:
    assert render_override(_answers()) is None
    override = render_override(_answers(port=9090))
    assert override is not None and "9090:8080" in override


def test_mask_hides_secrets_and_dsn_password() -> None:
    text = "GATEWAY_API_KEY=secret\nD=AUTH=1\ndsn: postgresql://rag:pw@host:1/rag\n"
    masked = mask(text)
    assert "secret" not in masked
    assert "pw@host" not in masked


def test_write_all_refuses_then_backs_up(tmp_path: Path) -> None:
    files = render_all(_answers(), root=tmp_path)
    write_all(files, force=False)

    with pytest.raises(FileExistsError):
        write_all(render_all(_answers(), root=tmp_path), force=False)

    write_all(render_all(_answers(), root=tmp_path), force=True)
    backups = list(tmp_path.glob(".env.bak.*"))
    assert backups, "覆盖时应留下备份"


def test_write_all_sets_private_mode(tmp_path: Path) -> None:
    if os.name == "nt":
        pytest.skip("Windows 的 chmod 只映射只读位，没有 0600 语义")
    files = render_all(_answers(), root=tmp_path)
    write_all(files)
    env_mode = (tmp_path / ".env").stat().st_mode & 0o777
    assert env_mode == 0o600


@respx.mock
def test_probe_embedding_ok() -> None:
    respx.post("https://api.siliconflow.cn/v1/embeddings").mock(
        return_value=httpx.Response(200, json={"data": [{"index": 0, "embedding": [0.1] * 4}]})
    )
    result = probe_embedding(_answers())
    assert result.ok is True
    assert result.dim == 4


@respx.mock
def test_probe_embedding_reports_dim_mismatch() -> None:
    respx.post("https://api.siliconflow.cn/v1/embeddings").mock(
        return_value=httpx.Response(200, json={"data": [{"index": 0, "embedding": [0.1] * 3}]})
    )
    result = probe_embedding(_answers())
    assert result.ok is False
    assert "返回维度 3" in result.detail


@respx.mock
def test_probe_embedding_reports_unreachable() -> None:
    respx.post("https://api.siliconflow.cn/v1/embeddings").mock(
        side_effect=httpx.ConnectError("boom")
    )
    result = probe_embedding(_answers())
    assert result.ok is False
    assert "探测失败" in result.detail
