"""`tracerag init` 的探测：模型连通与维度、数据库状态、维度对齐。"""

from __future__ import annotations

from dataclasses import dataclass

from tracerag.core.contracts import EmbeddingSpec
from tracerag.onboarding.answers import Answers
from tracerag.providers.embedding.bailian import BailianEmbedder
from tracerag.providers.embedding.base import Embedder
from tracerag.providers.embedding.openai_compatible import OpenAICompatibleEmbedder
from tracerag.providers.embedding.siliconflow import SiliconFlowEmbedder
from tracerag.store.db import connect
from tracerag.store.migrate import migrate
from tracerag.store.schema import (
    EmbeddingDimError,
    embedding_column_type,
    parse_vector_type,
    set_embedding_dim,
)

PROBE_TEXT = "ping"


@dataclass
class ProbeResult:
    ok: bool
    detail: str
    dim: int | None = None


@dataclass
class DbState:
    reachable: bool
    migrations: int = 0
    column_dim: int | None = None
    detail: str = ""


def build_probe_embedder(answers: Answers) -> Embedder:
    spec = EmbeddingSpec(
        model_id=answers.embedding_model,
        dim=answers.embedding_dim,
        revision="v1",
        query_prefix=answers.query_prefix(),
    )
    if answers.mode != "local" and answers.provider == "siliconflow":
        return SiliconFlowEmbedder(
            spec=spec, api_key=answers.api_key, base_url=answers.api_base_url
        )
    if answers.mode != "local" and answers.provider == "bailian":
        return BailianEmbedder(spec=spec, api_key=answers.api_key, base_url=answers.api_base_url)
    return OpenAICompatibleEmbedder(
        spec=spec,
        base_url=answers.api_base_url,
        api_key=answers.api_key or None,
        api_key_env="" if answers.api_key else "TRACERAG_MODEL_API_KEY",
        batch_size=1,
        max_retries=1,
    )


def probe_embedding(answers: Answers) -> ProbeResult:
    """发一次最小请求：既验证连通，也验证真实返回维度。"""
    try:
        embedder = build_probe_embedder(answers)
    except RuntimeError as exc:  # 缺 key 等配置问题
        return ProbeResult(False, f"无法构造 embedding 客户端：{exc}")
    try:
        vector = embedder.embed_query(PROBE_TEXT)
    except ValueError as exc:  # 维度不一致等协议层问题，原样透出更清楚
        return ProbeResult(False, str(exc))
    except Exception as exc:  # noqa: BLE001 - 探测失败要转成人能看懂的提示
        return ProbeResult(
            False,
            f"embedding 探测失败（检查 key / URL / 服务是否启动）：{type(exc).__name__}: {exc}",
        )
    dim = len(vector)
    if dim != answers.embedding_dim:
        return ProbeResult(
            False,
            f"返回 {dim} 维，与配置 {answers.embedding_dim} 不一致；请改 dim 或换模型",
            dim,
        )
    return ProbeResult(True, f"连通，{dim} 维", dim)


def probe_database(dsn: str) -> DbState:
    try:
        conn = connect(dsn)
    except Exception as exc:  # noqa: BLE001
        return DbState(False, detail=f"数据库不可达：{type(exc).__name__}: {exc}")
    try:
        count_row = conn.execute(
            "SELECT count(*) AS n FROM rag.schema_migrations"
        ).fetchone()
        migrations = int(count_row["n"]) if count_row else 0
        try:
            column_type = embedding_column_type(conn)
        except EmbeddingDimError as exc:
            return DbState(True, migrations, None, str(exc))
        return DbState(True, migrations, parse_vector_type(column_type), "")
    except Exception as exc:  # noqa: BLE001
        return DbState(True, 0, None, f"读取库状态失败：{type(exc).__name__}: {exc}")
    finally:
        conn.close()


def apply_migrations(dsn: str) -> list[str]:
    return migrate(dsn)


def align_dimension(dsn: str, dim: int, *, fix: bool) -> tuple[bool, str]:
    """把列维度对齐到配置；``fix=False`` 时只报告不动手。"""
    state = probe_database(dsn)
    if not state.reachable:
        return False, state.detail
    if state.column_dim == dim:
        return True, f"列已是 vector({dim})"
    fix_cmd = f"tracerag db set-embedding-dim --dim {dim} --drop-embeddings"
    if not fix:
        return False, (
            f"列是 vector({state.column_dim})，配置要求 {dim}；"
            f"确认要重建请加 --fix-dim（会清空旧向量），或手工执行 `{fix_cmd}`"
        )
    conn = connect(dsn)
    try:
        change = set_embedding_dim(conn, dim, drop_embeddings=True)
        conn.commit()
    finally:
        conn.close()
    return True, "；".join(change.actions)
