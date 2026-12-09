"""跨服务共享的数据契约。

只放稳定字段，不放厂商 SDK 类型；所有模型可 JSON 序列化，便于写 trace 和消息。
"""

from __future__ import annotations

import hashlib
from enum import StrEnum
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, computed_field


class EmbeddingSpec(BaseModel):
    """向量空间标识。

    任一字段变化都会改变 fingerprint，意味着旧的向量不能复用。
    """

    model_config = ConfigDict(frozen=True)

    model_id: str
    dim: int = Field(default=1024, ge=1)
    revision: str = "v1"
    query_prefix: str = ""
    doc_prefix: str = ""
    normalize: bool = True
    max_tokens: int = Field(default=8192, ge=1)
    extra: dict[str, str] = Field(default_factory=dict)

    @property
    def spec_id(self) -> str:
        return f"{self.model_id}@{self.dim}@{self.revision}"

    def fingerprint(self) -> str:
        raw = "|".join(
            [
                self.spec_id,
                self.query_prefix,
                self.doc_prefix,
                str(int(self.normalize)),
                str(self.max_tokens),
                *sorted(f"{k}={v}" for k, v in self.extra.items()),
            ]
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


class GateVerdict(StrEnum):
    FULL = "full"
    PARTIAL = "partial"
    NONE = "none"


class GateDecision(BaseModel):
    verdict: GateVerdict
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    required_facts: list[str] = Field(default_factory=list)
    covered_facts: list[str] = Field(default_factory=list)
    missing_facts: list[str] = Field(default_factory=list)
    conflict: bool = False
    conflict_pairs: list[list[int]] = Field(default_factory=list)
    #: 判定器失败/不可用；这是“无意见”，不是“不可答”。
    degraded: bool = False

    @computed_field  # type: ignore[prop-decorator]
    @property
    def explain(self) -> str:
        """把判决翻译成一句人话；只做表述，不改变判决本身。

        调用方拿到的 JSON 里因此既有结构化字段（机器用），也有这句（前端与日志用），
        不用再各自维护一份"为什么这次是 partial"的文案。
        """
        missing = "；".join(item for item in self.missing_facts[:3] if item)
        if self.degraded:
            reason = missing or "判定器不可用"
            return f"判定器不可用（{reason}），本次按部分可答处理，可信度下降。"
        if self.verdict is GateVerdict.NONE:
            if missing:
                return f"证据不足，按拒答处理（缺：{missing}）。"
            return "证据不足，按拒答处理。"
        if self.verdict is GateVerdict.PARTIAL:
            return f"证据只覆盖一部分（缺：{missing}）。" if missing else "证据只覆盖一部分。"
        return "证据覆盖了问题所需的关键事实。"


class Citation(BaseModel):
    index: int = Field(ge=1)
    chunk_id: str
    doc_id: str
    page_from: int = Field(ge=1)
    page_to: int = Field(ge=1)
    # 章节路径：无分页文档（docx/纯文本）唯一的可读定位；有分页时作为页码的补充。
    section_path: list[str] = Field(default_factory=list)
    claim_refs: list[int] = Field(default_factory=list)


class Evidence(BaseModel):
    chunk_id: str
    doc_id: str
    idx: int = Field(ge=0)
    text: str
    section_path: list[str] = Field(default_factory=list)
    page_from: int = Field(ge=1)
    page_to: int = Field(ge=1)
    parent_id: str | None = None
    parent_text: str | None = None
    vec_score: float | None = None
    lex_score: float | None = None
    rrf_score: float | None = None
    rerank_score: float | None = None


class ClaimSupport(BaseModel):
    """一句答案 claim 的 NLI 支持结果。"""

    claim: str
    citation_indices: list[int] = Field(default_factory=list)
    evidence_chunk_ids: list[str] = Field(default_factory=list)
    label: str
    entailment: float = Field(default=0.0, ge=0.0, le=1.0)
    contradiction: float = Field(default=0.0, ge=0.0, le=1.0)
    supported: bool = False


class AnswerSupport(BaseModel):
    """答案整体支持度。"""

    supported: bool
    support_rate: float = Field(ge=0.0, le=1.0)
    coverage: float = Field(ge=0.0, le=1.0, description="带引用的 claim 占比")
    claims: list[ClaimSupport] = Field(default_factory=list)
    unsupported_claims: int = 0
    contradicted_claims: int = 0
    threshold: float = Field(default=0.5, ge=0.0, le=1.0)


class TraceRecord(BaseModel):
    """一次请求的完整快照；request_id 由 Gateway 生成并透传。"""

    request_id: UUID
    session_id: str | None = None
    arm: str = "control"
    experiment_id: str | None = None
    query: str
    config_version: str
    index_version: str
    candidates: list[dict[str, Any]] = Field(default_factory=list)
    gate: GateDecision | None = None
    context: list[dict[str, Any]] = Field(default_factory=list)
    answer: str | None = None
    citations: list[Citation] = Field(default_factory=list)
    support: AnswerSupport | None = None
    latency_ms: dict[str, float] = Field(default_factory=dict)
    cost_cny: float = Field(default=0.0, ge=0.0)


__all__ = [
    "Citation",
    "AnswerSupport",
    "ClaimSupport",
    "EmbeddingSpec",
    "Evidence",
    "GateDecision",
    "GateVerdict",
    "TraceRecord",
]
