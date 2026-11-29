"""配置加载：YAML + 环境变量。

优先级：显式入参 > 环境变量（RAG_ 前缀，嵌套用 __）> YAML > 默认值。
示例：RAG_RETRIEVAL__RECALL_K=80 覆盖 retrieval.recall_k。
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict, YamlConfigSettingsSource


class AppConfig(BaseModel):
    env: str = "dev"
    control_holdout_ratio: float = Field(default=0.10, ge=0.0, le=1.0)
    log_level: str = "INFO"


class DatabaseConfig(BaseModel):
    dsn: str = "postgresql://rag@127.0.0.1:15432/rag"
    pool_min: int = 1
    pool_max: int = 4


class EmbeddingConfig(BaseModel):
    provider: str = "local"
    base_url: str = "http://127.0.0.1:8770"
    api_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    model: str = "qwen3-embedding-0.6b"
    dim: int = 1024
    revision: str = "v1"
    query_prefix: str = "Instruct: 给定检索查询，找出能回答该问题的段落\nQuery: "
    doc_prefix: str = ""


class RerankConfig(BaseModel):
    provider: str = "local"
    base_url: str = "http://127.0.0.1:8770"
    model: str = "bge-reranker-v2-m3"
    top_n: int = 30


class LLMConfig(BaseModel):
    provider: str = "deepseek"
    model: str = "deepseek-chat"
    base_url: str = "https://api.deepseek.com/v1"
    temperature: float = 0.1
    max_tokens: int = 1200


class ModelsConfig(BaseModel):
    embedding: EmbeddingConfig = Field(default_factory=EmbeddingConfig)
    rerank: RerankConfig = Field(default_factory=RerankConfig)
    llm: LLMConfig = Field(default_factory=LLMConfig)


class RetrievalConfig(BaseModel):
    recall_k: int = Field(default=50, ge=1)
    ef_search: int = Field(default=64, ge=1)
    rerank_top_n: int = Field(default=30, ge=1)
    top_k: int = Field(default=8, ge=1)
    rrf_k: int = Field(default=60, ge=1)
    hybrid: bool = False
    context_budget: int = Field(default=6000, ge=1)
    max_items: int = Field(default=8, ge=1)


class GateConfig(BaseModel):
    mode: str = "llm_judge"
    threshold: float = Field(default=0.55, ge=0.0, le=1.0)


class NliConfig(BaseModel):
    provider: str = "local"
    base_url: str = "http://127.0.0.1:8773"
    model: str = "Erlangshen-Roberta-330M-NLI"
    contradiction_threshold: float = Field(default=0.5, ge=0.0, le=1.0)


class GuardrailConfig(BaseModel):
    ood_leak_rate_max: float = Field(default=0.12, ge=0.0, le=1.0)
    faithfulness_min: float = Field(default=0.85, ge=0.0, le=1.0)
    p95_retrieval_ms_max: int = Field(default=2000, ge=1)
    cost_per_query_max_cny: float = Field(default=0.03, ge=0.0)
    answer_rate_min: float = Field(default=0.60, ge=0.0, le=1.0)
    error_rate_max: float = Field(default=0.02, ge=0.0, le=1.0)


class AutopilotConfig(BaseModel):
    enabled: bool = True
    control_ratio: float = Field(default=0.10, ge=0.0, le=1.0)
    max_changes_per_week: int = Field(default=5, ge=0)
    min_sample_per_arm: int = Field(default=200, ge=1)
    cooldown_days: int = Field(default=7, ge=0)
    guardrails: GuardrailConfig = Field(default_factory=GuardrailConfig)


class Settings(BaseSettings):
    app: AppConfig = Field(default_factory=AppConfig)
    database: DatabaseConfig = Field(default_factory=DatabaseConfig)
    models: ModelsConfig = Field(default_factory=ModelsConfig)
    retrieval: RetrievalConfig = Field(default_factory=RetrievalConfig)
    gate: GateConfig = Field(default_factory=GateConfig)
    nli: NliConfig = Field(default_factory=NliConfig)
    autopilot: AutopilotConfig = Field(default_factory=AutopilotConfig)

    model_config = SettingsConfigDict(
        env_prefix="RAG_",
        env_nested_delimiter="__",
        extra="ignore",
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings,
        env_settings,
        dotenv_settings,
        file_secret_settings,
    ):
        """YAML 只作为 env 之后的来源；文件不存在时直接跳过。"""
        sources = [init_settings, env_settings]
        yaml_file = Path(os.environ.get("RAG_CONFIG", "config.yaml"))
        if yaml_file.is_file():
            sources.append(YamlConfigSettingsSource(settings_cls, yaml_file=yaml_file))
        sources.append(file_secret_settings)
        return tuple(sources)


def load_settings(path: str | Path | None = None) -> Settings:
    """读取配置；path 为空时依次看 RAG_CONFIG / config.yaml / 默认值。"""
    if path is not None:
        os.environ["RAG_CONFIG"] = str(path)
    return Settings()


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """应用进程内复用；测试需要新配置时用 load_settings。"""
    return load_settings()


__all__ = [
    "AppConfig",
    "AutopilotConfig",
    "DatabaseConfig",
    "EmbeddingConfig",
    "GateConfig",
    "GuardrailConfig",
    "LLMConfig",
    "ModelsConfig",
    "RerankConfig",
    "RetrievalConfig",
    "Settings",
    "get_settings",
    "load_settings",
]
