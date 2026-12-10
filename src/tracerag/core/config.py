"""配置加载：YAML + 环境变量。

优先级：显式入参 > 环境变量（TRACERAG_ 前缀，嵌套用 __）> YAML > 默认值。
示例：TRACERAG_RETRIEVAL__RECALL_K=80 覆盖 retrieval.recall_k。
"""

from __future__ import annotations

import hashlib
import json
import os
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict, YamlConfigSettingsSource


class AppConfig(BaseModel):
    env: str = "dev"
    control_holdout_ratio: float = Field(default=0.10, ge=0.0, le=1.0)
    log_level: str = "INFO"
    #: 配额重置与调度的时区（IANA 名，如 Asia/Shanghai、UTC、America/New_York）。
    timezone: str = "Asia/Shanghai"


class DatabaseConfig(BaseModel):
    dsn: str = "postgresql://rag@127.0.0.1:15432/rag"
    #: 用户上传库（第二个 PG 库，同一个 rag schema）；为空表示不启用用户语料。
    user_dsn: str = ""
    pool_min: int = 1
    pool_max: int = 4


class ChunkingConfig(BaseModel):
    """切分参数。改任一项都会改变 ``index_version``（见 ``chunking.chunker_version_for``）。"""

    target_tokens: int = Field(default=512, ge=64, le=4096)
    max_tokens: int = Field(default=800, ge=64, le=8192)
    overlap_tokens: int = Field(default=64, ge=0, le=1024)
    parent_target_tokens: int = Field(default=1536, ge=128, le=16384)


class PromptsConfig(BaseModel):
    """系统提示词来源：内置语言（zh/en）+ 可选的覆盖目录。"""

    language: str = "zh"
    #: 非空时，目录下的 ``<name>.md`` 覆盖内置提示词；缺的仍用内置。
    dir: str = ""


class EmbeddingConfig(BaseModel):
    provider: str = "local"
    #: `local` / `openai_compatible` 用的地址；云端 provider 用 `api_base_url`。
    base_url: str = "http://127.0.0.1:8770"
    api_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    model: str = "qwen3-embedding-0.6b"
    dim: int = 1024
    revision: str = "v1"
    query_prefix: str = "Instruct: 给定检索查询，找出能回答该问题的段落\nQuery: "
    doc_prefix: str = ""
    #: 通用 provider 的 key 环境变量名；留空表示不带鉴权（本地 vLLM / Ollama）。
    api_key_env: str = ""


class RerankStageConfig(BaseModel):
    provider: str = "local"
    base_url: str = "http://127.0.0.1:8770"
    api_base_url: str = "https://dashscope.aliyuncs.com"
    model: str = "bge-reranker-v2-m3"
    api_key_env: str = ""


class RerankConfig(BaseModel):
    provider: str = "local"
    base_url: str = "http://127.0.0.1:8770"
    # 云端只用于基线校准；默认不参与本地部署。
    api_base_url: str = "https://dashscope.aliyuncs.com"
    model: str = "bge-reranker-v2-m3"
    api_key_env: str = ""
    top_n: int = 30
    #: provider=cascade 时，本地粗排保留的条数；精排再从中选 top_n。
    coarse_keep: int = Field(default=30, ge=1)
    coarse: RerankStageConfig | None = None
    fine: RerankStageConfig | None = None


class LLMConfig(BaseModel):
    provider: str = "deepseek"
    model: str = "deepseek-chat"
    base_url: str = "https://api.deepseek.com/v1"
    temperature: float = 0.1
    max_tokens: int = 1200
    #: 通用 provider 的 key 环境变量名；留空表示不带鉴权。
    api_key_env: str = ""
    # 仅用于 trace 成本估算；不同供应商/时期价格不同，默认 0 表示“未配置”。
    input_price_per_1k: float = Field(default=0.0, ge=0.0)
    output_price_per_1k: float = Field(default=0.0, ge=0.0)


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
    # rerank 默认直接按精排分；rrf 表示 dense 名次 + rerank 名次融合。
    rerank_fusion: str = "rerank"
    rrf_dense_weight: float = Field(default=1.0, ge=0.0)
    rrf_rerank_weight: float = Field(default=2.0, ge=0.0)
    hybrid: bool = False
    # 词法召回（BM25）。默认关闭：先用评测证明它在这份语料上不掉分，再改默认值。
    lexical: bool = False
    bm25_k1: float = Field(default=1.2, gt=0.0)
    bm25_b: float = Field(default=0.75, ge=0.0, le=1.0)
    # 词法候选池上限；只影响单次查询的候选数，不影响索引。
    lexical_candidates: int = Field(default=500, ge=1)
    rrf_lexical_weight: float = Field(default=1.0, ge=0.0)
    context_budget: int = Field(default=6000, ge=1)
    max_items: int = Field(default=8, ge=1)
    #: HNSW 建索引参数；只在重建索引时生效（`tracerag db set-embedding-dim`）。
    hnsw_m: int = Field(default=16, ge=4, le=64)
    hnsw_ef_construction: int = Field(default=200, ge=4, le=1000)


class GateConfig(BaseModel):
    mode: str = "llm_judge"
    #: 已废弃：置信度分档不可比，Phase 1 起不再用 threshold 控制拒答。
    threshold: float = Field(default=0.55, ge=0.0, le=1.0)
    #: strict: partial 也拒答；balanced: partial 回答并标注；helpful: 保留给退避回答。
    response_mode: str = "balanced"
    refuse_on_conflict: bool = False
    degraded_action: str = "answer"
    partial_min_coverage: float = Field(default=0.0, ge=0.0, le=1.0)
    evidence_max_items: int = Field(default=8, ge=1)
    evidence_budget_tokens: int = Field(default=3000, ge=200)


class NliConfig(BaseModel):
    provider: str = "local"
    base_url: str = "http://127.0.0.1:8773"
    model: str = "Erlangshen-Roberta-330M-NLI"
    contradiction_threshold: float = Field(default=0.5, ge=0.0, le=1.0)
    # 在线 claim 支持默认关闭：NLI 是可选本地服务，缺失时不能拖慢主链路。
    online: bool = False
    timeout_s: float = Field(default=10.0, gt=0.0)
    support_threshold: float = Field(default=0.5, ge=0.0, le=1.0)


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
    significance_alpha: float = Field(default=0.05, gt=0.0, le=1.0)
    cooldown_days: int = Field(default=7, ge=0)
    guardrails: GuardrailConfig = Field(default_factory=GuardrailConfig)


class CanaryConfig(BaseModel):
    enabled: bool = False
    experiment_id: str = ""
    ratio: float = Field(default=0.05, ge=0.0, le=1.0)
    treatment_rerank_fusion: str = "rrf"


class DashboardConfig(BaseModel):
    refresh_seconds: int = Field(default=10, ge=0)


class StorageConfig(BaseModel):
    """原始文档存放目录（demo 下载原文用）。"""

    root: Path = Path("storage")


class AuthConfig(BaseModel):
    jwt_secret: str = "dev-only-change-me-please"
    jwt_issuer: str = "rag-auth"
    jwt_audience: str = "rag-demo"
    access_ttl_minutes: int = Field(default=30, ge=1, le=1440)
    refresh_ttl_days: int = Field(default=14, ge=1, le=90)
    captcha_ttl_seconds: int = Field(default=300, ge=30, le=1800)
    email_code_ttl_seconds: int = Field(default=600, ge=60, le=3600)
    email_code_resend_seconds: int = Field(default=60, ge=10, le=600)
    # resend | smtp | log；空字符串表示按已配置的 key/host 自动选择。
    email_provider: str = "log"
    email_dev_mode: bool = True
    resend_api_key: str = ""
    resend_from: str = "no-reply@example.com"
    resend_base_url: str = "https://api.resend.com"
    smtp_host: str = ""
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = "no-reply@example.com"
    smtp_starttls: bool = True
    cors_origins: list[str] = Field(default_factory=lambda: ["http://127.0.0.1:3000"])


class Settings(BaseSettings):
    app: AppConfig = Field(default_factory=AppConfig)
    database: DatabaseConfig = Field(default_factory=DatabaseConfig)
    chunking: ChunkingConfig = Field(default_factory=ChunkingConfig)
    models: ModelsConfig = Field(default_factory=ModelsConfig)
    prompts: PromptsConfig = Field(default_factory=PromptsConfig)
    retrieval: RetrievalConfig = Field(default_factory=RetrievalConfig)
    gate: GateConfig = Field(default_factory=GateConfig)
    nli: NliConfig = Field(default_factory=NliConfig)
    autopilot: AutopilotConfig = Field(default_factory=AutopilotConfig)
    canary: CanaryConfig = Field(default_factory=CanaryConfig)
    dashboard: DashboardConfig = Field(default_factory=DashboardConfig)
    storage: StorageConfig = Field(default_factory=StorageConfig)
    auth: AuthConfig = Field(default_factory=AuthConfig)

    model_config = SettingsConfigDict(
        env_prefix="TRACERAG_",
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
        yaml_file = Path(os.environ.get("TRACERAG_CONFIG", "config.yaml"))
        if yaml_file.is_file():
            sources.append(
                YamlConfigSettingsSource(
                    settings_cls, yaml_file=yaml_file, yaml_file_encoding="utf-8"
                )
            )
        sources.append(file_secret_settings)
        return tuple(sources)

    @property
    def config_version(self) -> str:
        """由当前生效配置派生的稳定版本号，用作 trace 的可回放锚点。

        提示词在文件里，不在 model_dump 中，所以额外折入内容指纹；
        提示词缺失/损坏时退化为 ``unavailable``，不让 ``config show`` 直接崩。
        """
        payload = json.dumps(self.model_dump(mode="json"), sort_keys=True, ensure_ascii=False)
        try:
            from tracerag.prompts import fingerprint

            prompts = fingerprint(self.prompts.language, self.prompts.dir)
        except Exception:  # noqa: BLE001 - 提示词问题不应阻断配置展示
            prompts = "unavailable"
        raw = f"{payload}|prompts:{prompts}"
        return "c-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:10]


def _load_dotenv() -> None:
    """把仓库根目录的 `.env` 读进进程环境（不覆盖已存在的变量）。

    compose 部署由容器注入环境变量；本地 CLI 没有这一层，`.env` 里的模型 key
    对 provider 不可见（provider 直接读 ``os.environ``）。
    """
    try:
        from dotenv import load_dotenv
    except ImportError:  # pragma: no cover - pydantic-settings 自带依赖
        return
    load_dotenv(dotenv_path=Path(".env"), override=False)


def load_settings(path: str | Path | None = None) -> Settings:
    """读取配置；path 为空时依次看 TRACERAG_CONFIG / config.yaml / 默认值。"""
    _load_dotenv()
    if path is None:
        return Settings()
    previous = os.environ.get("TRACERAG_CONFIG")
    os.environ["TRACERAG_CONFIG"] = str(path)
    try:
        return Settings()
    finally:
        # 不把一次显式加载永久写进进程环境，否则后续 Settings() 会被污染。
        if previous is None:
            os.environ.pop("TRACERAG_CONFIG", None)
        else:
            os.environ["TRACERAG_CONFIG"] = previous


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """应用进程内复用；测试需要新配置时用 load_settings。"""
    return load_settings()


__all__ = [
    "AppConfig",
    "AuthConfig",
    "AutopilotConfig",
    "CanaryConfig",
    "ChunkingConfig",
    "DashboardConfig",
    "DatabaseConfig",
    "EmbeddingConfig",
    "GateConfig",
    "GuardrailConfig",
    "LLMConfig",
    "ModelsConfig",
    "PromptsConfig",
    "RerankConfig",
    "RetrievalConfig",
    "Settings",
    "get_settings",
    "load_settings",
]
