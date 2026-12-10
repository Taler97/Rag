"""`tracerag init` 的输入模型与供应商预设。

交互收集与 ``--answers`` 文件最终都落到 :class:`Answers`，后续渲染/探测只认它。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any

import yaml

MODES = ("cloud", "local", "mixed")
PROVIDERS = ("siliconflow", "bailian", "openai_compatible")

#: 预设：base_url / key 环境变量 / 默认模型 / embedding 前缀。
PRESETS: dict[str, dict[str, str]] = {
    "siliconflow": {
        "api_base_url": "https://api.siliconflow.cn/v1",
        "rerank_api_base_url": "https://api.siliconflow.cn/v1",
        "key_env": "SILICONFLOW_API_KEY",
        "embedding_model": "Qwen/Qwen3-Embedding-0.6B",
        "embedding_prefix": "Instruct: 给定检索查询，找出能回答该问题的段落\nQuery: ",
        "rerank_model": "Qwen/Qwen3-Reranker-0.6B",
        "llm_model": "Qwen/Qwen2.5-32B-Instruct",
    },
    "bailian": {
        "api_base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        # 百炼的 rerank 走原生路径，不带 compatible-mode 前缀。
        "rerank_api_base_url": "https://dashscope.aliyuncs.com",
        "key_env": "DASHSCOPE_API_KEY",
        "embedding_model": "text-embedding-v4",
        "embedding_prefix": "",
        "rerank_model": "qwen3-rerank",
        "llm_model": "qwen-plus",
    },
    "openai_compatible": {
        "api_base_url": "http://127.0.0.1:8000/v1",
        "rerank_api_base_url": "",
        "key_env": "",
        "embedding_model": "bge-m3",
        "embedding_prefix": "",
        "rerank_model": "bge-reranker-v2-m3",
        "llm_model": "qwen2.5-7b-instruct",
    },
}


class InitError(RuntimeError):
    """初始化过程中的用户可读错误。"""


@dataclass
class Answers:
    mode: str = "cloud"
    provider: str = "siliconflow"
    api_key: str = ""
    api_base_url: str = ""
    rerank_api_base_url: str = ""
    embedding_model: str = ""
    embedding_dim: int = 1024
    rerank_model: str = ""
    llm_model: str = ""
    timezone: str = "Asia/Shanghai"
    corpus: str = ""
    port: int = 8080
    gateway_key: str = ""
    postgres_password: str = ""
    auth_jwt_secret: str = ""

    def resolve(self) -> Answers:
        """用预设补齐空字段，并做基本校验。"""
        if self.mode not in MODES:
            raise InitError(f"未知部署形态 {self.mode!r}；可选 {MODES}")
        if self.provider not in PROVIDERS:
            raise InitError(f"未知供应商 {self.provider!r}；可选 {PROVIDERS}")
        preset = PRESETS[self.provider]
        self.api_base_url = self.api_base_url or preset["api_base_url"]
        self.rerank_api_base_url = (
            self.rerank_api_base_url or preset["rerank_api_base_url"] or self.api_base_url
        )
        self.embedding_model = self.embedding_model or preset["embedding_model"]
        self.rerank_model = self.rerank_model or preset["rerank_model"]
        self.llm_model = self.llm_model or preset["llm_model"]
        if self.mode != "local" and not self.api_key:
            raise InitError("云部署必须提供 API Key（或改用 --mode local）")
        if not 1 <= self.embedding_dim <= 2000:
            raise InitError("embedding 维度必须在 1..2000（HNSW 上限）")
        if not 1 <= self.port <= 65535:
            raise InitError("端口必须在 1..65535")
        return self

    def key_env(self) -> str:
        return PRESETS[self.provider]["key_env"]

    def query_prefix(self) -> str:
        return PRESETS[self.provider]["embedding_prefix"]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def load_answers(path: Path) -> Answers:
    """从 YAML 读取；未知字段直接报错，避免拼写错误被静默忽略。"""
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise InitError(f"{path} 必须是 YAML 映射")
    known = {item.name for item in fields(Answers)}
    unknown = set(raw) - known
    if unknown:
        raise InitError(f"{path} 含未知字段：{sorted(unknown)}；可用字段：{sorted(known)}")
    return Answers(**raw).resolve()


def collect_interactive(
    defaults: Answers | None = None,
    *,
    ask: Any = input,
    ask_secret: Any = None,
) -> Answers:
    """逐题收集；空输入保留默认值。"""
    base = defaults or Answers()
    mode = ask(f"部署形态 1)全云 2)全本地 3)混合 [{base.mode}]: ").strip() or base.mode
    mode = {"1": "cloud", "2": "local", "3": "mixed"}.get(mode, mode)

    provider = base.provider
    if mode != "local":
        provider = (
            ask(f"模型供应商 1)SiliconFlow 2)百炼 3)自建OpenAI兼容 [{base.provider}]: ").strip()
            or base.provider
        )
        provider = {"1": "siliconflow", "2": "bailian", "3": "openai_compatible"}.get(
            provider, provider
        )
    else:
        provider = "openai_compatible"

    api_base_url = ""
    api_key = ""
    if provider == "openai_compatible":
        api_base_url = (
            ask(f"OpenAI 兼容地址 [{PRESETS['openai_compatible']['api_base_url']}]: ").strip()
            or PRESETS["openai_compatible"]["api_base_url"]
        )
        if mode != "local":
            api_key = (ask_secret or _default_secret)(f"{provider} API Key: ")
    else:
        api_key = (ask_secret or _default_secret)(f"{provider} API Key: ")

    preset = PRESETS[provider]
    embedding_model = (
        ask(f"embedding 模型 [{preset['embedding_model']}]: ").strip()
        or preset["embedding_model"]
    )
    dim_raw = ask(f"embedding 维度 [{base.embedding_dim}]: ").strip()
    rerank_model = (
        ask(f"rerank 模型（留空跳过）[{preset['rerank_model']}]: ").strip()
        or preset["rerank_model"]
    )
    llm_model = ask(f"LLM 模型 [{preset['llm_model']}]: ").strip() or preset["llm_model"]
    corpus = ask("语料目录（可空）: ").strip()
    timezone = ask(f"时区 [{base.timezone}]: ").strip() or base.timezone

    return Answers(
        mode=mode,
        provider=provider,
        api_key=api_key,
        api_base_url=api_base_url,
        embedding_model=embedding_model,
        embedding_dim=int(dim_raw) if dim_raw else base.embedding_dim,
        rerank_model=rerank_model,
        llm_model=llm_model,
        timezone=timezone,
        corpus=corpus,
    ).resolve()


def _default_secret(prompt: str) -> str:
    import getpass

    return getpass.getpass(prompt)
