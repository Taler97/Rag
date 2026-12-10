"""`tracerag config check`：当前配置 vs 真实环境的只读自检。

不修改任何东西；有 ❌ 时退出码 1，供脚本判断。
"""

from __future__ import annotations

from dataclasses import dataclass

from tracerag.core.config import Settings
from tracerag.providers.embedding import build_embedder, spec_from_settings
from tracerag.providers.llm import build_generator
from tracerag.providers.rerank import build_reranker
from tracerag.store.db import connect
from tracerag.store.migrate import migrate
from tracerag.store.schema import EmbeddingDimError, embedding_column_type, parse_vector_type

ICON = {"ok": "[ok]", "warn": "[warn]", "fail": "[fail]"}
PROBE_TEXT = "ping"


@dataclass
class CheckItem:
    name: str
    status: str  # ok | warn | fail
    detail: str


def run_checks(settings: Settings, *, skip_models: bool = False) -> list[CheckItem]:
    items: list[CheckItem] = []
    embedder = None

    # 1. provider 能否构造（密钥缺失会在这里暴露）
    try:
        embedder = build_embedder(settings)
        items.append(
            CheckItem(
                "embedding 配置",
                "ok",
                f"provider={settings.models.embedding.provider} "
                f"model={settings.models.embedding.model}",
            )
        )
    except Exception as exc:  # noqa: BLE001
        items.append(CheckItem("embedding 配置", "fail", f"无法构造：{exc}"))

    try:
        reranker = build_reranker(settings)
        items.append(
            CheckItem(
                "rerank 配置",
                "ok",
                "未启用" if reranker is None else f"provider={settings.models.rerank.provider}",
            )
        )
    except Exception as exc:  # noqa: BLE001
        items.append(CheckItem("rerank 配置", "fail", f"无法构造：{exc}"))

    try:
        build_generator(settings)
        items.append(CheckItem("llm 配置", "ok", f"provider={settings.models.llm.provider}"))
    except Exception as exc:  # noqa: BLE001
        items.append(CheckItem("llm 配置", "warn", f"无法构造（查询会返回 503）：{exc}"))

    # 2. 模型探测
    if skip_models:
        items.append(CheckItem("模型探测", "warn", "已按 --skip-models 跳过"))
    elif embedder is None:
        items.append(CheckItem("模型探测", "fail", "embedding 未构造成功，无法探测"))
    else:
        try:
            vector = embedder.embed_query(PROBE_TEXT)
            dim = len(vector)
            if dim == settings.models.embedding.dim:
                items.append(CheckItem("模型探测", "ok", f"{dim} 维"))
            else:
                items.append(
                    CheckItem(
                        "模型探测",
                        "fail",
                        f"返回 {dim} 维，配置要求 {settings.models.embedding.dim}",
                    )
                )
        except Exception as exc:  # noqa: BLE001
            items.append(
                CheckItem("模型探测", "fail", f"{type(exc).__name__}: {exc}")
            )

    # 3. 数据库
    try:
        conn = connect(settings.database.dsn)
    except Exception as exc:  # noqa: BLE001
        items.append(CheckItem("数据库", "fail", f"不可达：{type(exc).__name__}: {exc}"))
        return items

    try:
        try:
            pending = migrate(settings.database.dsn, dry_run=True)
        except Exception as exc:  # noqa: BLE001
            pending = []
            items.append(CheckItem("迁移", "warn", f"无法检查迁移：{exc}"))
        else:
            if pending:
                items.append(CheckItem("迁移", "fail", f"待应用 {len(pending)} 个：{pending}"))
            else:
                count = conn.execute(
                    "SELECT count(*) AS n FROM rag.schema_migrations"
                ).fetchone()
                items.append(
                    CheckItem("迁移", "ok", f"已应用 {int(count['n']) if count else 0} 个")
                )

        try:
            column_type = embedding_column_type(conn)
            column_dim = parse_vector_type(column_type)
        except EmbeddingDimError as exc:
            column_dim = None
            items.append(CheckItem("向量列", "fail", str(exc)))
        else:
            if column_dim == settings.models.embedding.dim:
                items.append(CheckItem("向量列", "ok", f"vector({column_dim})"))
            else:
                fix = (
                    "tracerag db set-embedding-dim "
                    f"--dim {settings.models.embedding.dim} --drop-embeddings"
                )
                items.append(
                    CheckItem(
                        "向量列",
                        "fail",
                        f"vector({column_dim}) ≠ 配置 {settings.models.embedding.dim}；"
                        f"执行 `{fix}`",
                    )
                )

        expected = spec_from_settings(settings).spec_id
        active = conn.execute("SELECT spec_id FROM rag.active_spec WHERE only_row").fetchone()
        active_spec = str(active["spec_id"]) if active else ""
        if active_spec == expected:
            items.append(CheckItem("生效 spec", "ok", expected))
        else:
            items.append(
                CheckItem(
                    "生效 spec",
                    "warn",
                    f"active_spec={active_spec or '(空)'}，配置是 {expected}；"
                    "索引可能不是这个模型建的",
                )
            )

        chunks = conn.execute("SELECT count(*) AS n FROM rag.chunks").fetchone()
        total = int(chunks["n"]) if chunks else 0
        if total:
            items.append(CheckItem("语料", "ok", f"{total} 个 chunk"))
        else:
            items.append(
                CheckItem("语料", "warn", "索引为空；下一步 tracerag ingest <语料> --activate")
            )
    finally:
        conn.close()

    return items


def has_failure(items: list[CheckItem]) -> bool:
    return any(item.status == "fail" for item in items)


def render(items: list[CheckItem]) -> str:
    width = max((len(item.name) for item in items), default=0)
    return "\n".join(
        f"{ICON[item.status]} {item.name.ljust(width)}  {item.detail}" for item in items
    )


def to_dict(items: list[CheckItem]) -> dict[str, object]:
    return {
        "ok": not has_failure(items),
        "items": [
            {"name": item.name, "status": item.status, "detail": item.detail} for item in items
        ],
    }

