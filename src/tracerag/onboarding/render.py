"""把 :class:`Answers` 渲染成 `.env` / `config.yaml` / compose override。

渲染与写盘分开：``render_all`` 只产出文本（可 dry-run），``write_all`` 负责
备份、原子替换与权限。
"""

from __future__ import annotations

import os
import re
import secrets
import time
from dataclasses import dataclass
from pathlib import Path

from tracerag.onboarding.answers import PRESETS, Answers

ENV_FILE = ".env"
CONFIG_FILE = "config.yaml"
OVERRIDE_FILE = "docker-compose.override.yml"

_SECRET_LINE = re.compile(r"^(\s*[\w]*(?:KEY|PASSWORD|SECRET)[\w]*\s*[:=]\s*)(\S+)$", re.M)
_DSN_PASSWORD = re.compile(r"(://[^:/@\s]+:)([^@\s]+)(@)")


@dataclass(frozen=True)
class RenderedFile:
    path: Path
    content: str
    mode: int = 0o644


def mask(text: str) -> str:
    """把密钥与 DSN 口令打码；dry-run 输出与日志都用它。"""
    text = _SECRET_LINE.sub(lambda m: f"{m.group(1)}****", text)
    return _DSN_PASSWORD.sub(lambda m: f"{m.group(1)}****{m.group(3)}", text)


def _secrets_or(answers: Answers) -> Answers:
    if not answers.gateway_key:
        answers.gateway_key = secrets.token_hex(16)
    if not answers.postgres_password:
        answers.postgres_password = secrets.token_hex(16)
    if not answers.auth_jwt_secret:
        answers.auth_jwt_secret = secrets.token_hex(32)
    return answers


def host_dsn(answers: Answers) -> str:
    return f"postgresql://rag:{answers.postgres_password}@127.0.0.1:15432/rag"


def _generic_key_env(answers: Answers) -> str:
    return "TRACERAG_MODEL_API_KEY" if answers.api_key else ""


def render_env(answers: Answers) -> str:
    """compose 读的 `.env`：密钥、DSN、模型 provider/地址。"""
    preset = PRESETS[answers.provider]
    cloud = answers.mode != "local"
    embedding_provider = answers.provider if cloud else "openai_compatible"
    lines = [
        "# 由 tracerag init 生成；含密钥，不要提交、不要外发。",
        f"GATEWAY_API_KEY={answers.gateway_key}",
        f"POSTGRES_PASSWORD={answers.postgres_password}",
        f"AUTH_JWT_SECRET={answers.auth_jwt_secret}",
        "",
        "TRACERAG_DATABASE__DSN=postgresql://rag:${POSTGRES_PASSWORD}@rag-postgres:5432/rag",
        "",
        f"TRACERAG_MODELS__EMBEDDING__PROVIDER={embedding_provider}",
        f"TRACERAG_MODELS__EMBEDDING__MODEL={answers.embedding_model}",
        f"TRACERAG_MODELS__EMBEDDING__DIM={answers.embedding_dim}",
        f"TRACERAG_MODELS__EMBEDDING__API_BASE_URL={answers.api_base_url}",
        f"TRACERAG_MODELS__EMBEDDING__BASE_URL={answers.api_base_url}",
        "",
        f"TRACERAG_MODELS__RERANK__PROVIDER={answers.provider if cloud else 'cohere'}",
        f"TRACERAG_MODELS__RERANK__MODEL={answers.rerank_model}",
        f"TRACERAG_MODELS__RERANK__API_BASE_URL={answers.rerank_api_base_url}",
        f"TRACERAG_MODELS__RERANK__BASE_URL={answers.rerank_api_base_url}",
        "",
        f"TRACERAG_MODELS__LLM__PROVIDER={_llm_provider(answers)}",
        f"TRACERAG_MODELS__LLM__MODEL={answers.llm_model}",
        f"TRACERAG_MODELS__LLM__BASE_URL={answers.api_base_url}",
        "",
        f"TRACERAG_APP__TIMEZONE={answers.timezone}",
    ]
    if answers.api_key:
        key_name = preset["key_env"] or "TRACERAG_MODEL_API_KEY"
        lines.append(f"{key_name}={answers.api_key}")
    return "\n".join(lines) + "\n"


def _llm_provider(answers: Answers) -> str:
    return {
        "siliconflow": "siliconflow",
        "bailian": "dashscope",
        "openai_compatible": "openai_compatible",
    }[answers.provider]


def render_config(answers: Answers) -> str:
    """CLI / 本地进程读的 `config.yaml`；不含密钥。"""
    preset = PRESETS[answers.provider]
    cloud = answers.mode != "local"
    key_env = preset["key_env"] if cloud else _generic_key_env(answers)
    embedding_provider = answers.provider if cloud else "openai_compatible"
    rerank_provider = answers.provider if cloud else "cohere"
    prefix = preset["embedding_prefix"].replace("\n", "\\n")
    lines = [
        "# 由 tracerag init 生成；密钥不在本文件，改用 .env / 环境变量。",
        "app:",
        f"  timezone: {answers.timezone}",
        "database:",
        f'  dsn: "{host_dsn(answers)}"',
        "  pool_min: 1",
        "  pool_max: 4",
        "chunking:",
        "  target_tokens: 512",
        "  max_tokens: 800",
        "  overlap_tokens: 64",
        "  parent_target_tokens: 1536",
        "models:",
        "  embedding:",
        f"    provider: {embedding_provider}",
        f"    model: {answers.embedding_model}",
        f"    dim: {answers.embedding_dim}",
        "    revision: v1",
        f'    query_prefix: "{prefix}"',
        '    doc_prefix: ""',
        f"    api_base_url: {answers.api_base_url}",
        f"    base_url: {answers.api_base_url}",
        f'    api_key_env: "{key_env}"',
        "  rerank:",
        f"    provider: {rerank_provider}",
        f"    model: {answers.rerank_model}",
        f"    api_base_url: {answers.rerank_api_base_url}",
        f"    base_url: {answers.rerank_api_base_url}",
        "    top_n: 30",
        f'    api_key_env: "{key_env}"',
        "  llm:",
        f"    provider: {_llm_provider(answers)}",
        f"    model: {answers.llm_model}",
        f"    base_url: {answers.api_base_url}",
        '    temperature: 0.1',
        "    max_tokens: 1200",
        f'    api_key_env: "{key_env}"',
    ]
    return "\n".join(lines) + "\n"


def render_override(answers: Answers) -> str | None:
    """只有非默认端口时才生成；compose 会自动加载 override。"""
    if answers.port == 8080:
        return None
    return (
        "# 由 tracerag init 生成：非默认网关端口。\n"
        "services:\n"
        "  gateway:\n"
        "    ports:\n"
        f'      - "127.0.0.1:{answers.port}:8080"\n'
    )


def render_all(answers: Answers, *, root: Path) -> list[RenderedFile]:
    _secrets_or(answers)
    files = [
        RenderedFile(root / ENV_FILE, render_env(answers), 0o600),
        RenderedFile(root / CONFIG_FILE, render_config(answers), 0o600),
    ]
    override = render_override(answers)
    if override is not None:
        files.append(RenderedFile(root / OVERRIDE_FILE, override, 0o644))
    return files


def write_all(
    files: list[RenderedFile],
    *,
    force: bool = False,
    dry_run: bool = False,
) -> list[str]:
    """写盘；已存在且未 ``force`` 时整体拒绝（不写一半）。"""
    existing = [item.path for item in files if item.path.exists()]
    if existing and not force:
        names = ", ".join(str(path) for path in existing)
        raise FileExistsError(f"{names} 已存在；如需覆盖请加 --force（会先备份）")

    if dry_run:
        return [f"[dry-run] 将写入 {item.path}" for item in files]

    actions: list[str] = []
    for item in files:
        if item.path.exists():
            backup = item.path.with_suffix(item.path.suffix + f".bak.{int(time.time())}")
            backup.write_text(item.path.read_text(encoding="utf-8"), encoding="utf-8")
            actions.append(f"已备份 {item.path} → {backup.name}")
        tmp = item.path.with_suffix(item.path.suffix + ".tmp")
        tmp.write_text(item.content, encoding="utf-8")
        os.chmod(tmp, item.mode)
        os.replace(tmp, item.path)
        actions.append(f"已写入 {item.path}（{oct(item.mode)[-3:]}）")
    return actions
