"""common 子模块。"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _package_version
from pathlib import Path
from typing import Any

from tracerag.chunking import ChunkerConfig
from tracerag.core.config import Settings, load_settings
from tracerag.ir.parser import SUPPORTED_SUFFIXES
from tracerag.store.db import connect
from tracerag.store.schema import EmbeddingDimError, assert_embedding_dim


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, default=str)

def _cli_version() -> str:
    try:
        return _package_version("tracerag")
    except PackageNotFoundError:  # 直接跑源码树、未安装成 distribution 时
        return "0.0.0+unknown"

def _mask_dsn(dsn: str) -> str:
    return re.sub(r"(://[^:/@]+:)[^@]+(@)", r"\1***\2", dsn)

def _settings(args: argparse.Namespace) -> Settings:
    return load_settings(getattr(args, "config", None))

def _dsn(args: argparse.Namespace, settings: Settings) -> str:
    return getattr(args, "dsn", None) or settings.database.dsn

def _chunker_config(settings: Settings) -> ChunkerConfig:
    """把 ``settings.chunking`` 转成切分器配置；默认值与历史行为一致。"""
    return ChunkerConfig(**settings.chunking.model_dump())

def _collect_ingest_inputs(
    paths: list[str], *, pattern: str | None, limit: int | None
) -> tuple[list[Path], dict[str, int]]:
    """展开目录、按扩展名过滤、去重；保持稳定的输入顺序。

    返回 ``(可入库文件, 被跳过的扩展名计数)``。跳过计数是给用户看的：
    目录里混着 ``.doc``/``.html`` 时，静默丢弃会让人以为全都入库了。
    """
    supported = SUPPORTED_SUFFIXES
    found: list[Path] = []
    missing: list[str] = []
    skipped: dict[str, int] = {}
    for raw in paths:
        path = Path(raw)
        if path.is_dir():
            found.extend(
                item for item in sorted(path.rglob(pattern or "*")) if item.is_file()
            )
        elif path.is_file():
            found.append(path)
        else:
            missing.append(raw)
    if missing:
        raise FileNotFoundError("路径不存在: " + ", ".join(missing))

    unique: list[Path] = []
    seen: set[Path] = set()
    for item in found:
        if item.suffix.lower() not in supported:
            key = item.suffix.lower() or "(无扩展名)"
            skipped[key] = skipped.get(key, 0) + 1
            continue
        resolved = item.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        unique.append(item)
    return (unique[:limit] if limit else unique), skipped

def _ingest_doc_id(path: Path) -> str:
    """doc_id 由相对路径决定：同一份文件重复入库走替换，换路径视为新文档。"""
    resolved = path.resolve()
    try:
        key = resolved.relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        key = resolved.as_posix()
    return "doc_" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]

def _assert_embedding_dim_or_exit(settings: Settings, dsn: str) -> None:
    """入库前核对列维度；不一致立刻退出，避免写到一半才由数据库报错。"""
    probe = connect(dsn)
    try:
        assert_embedding_dim(probe, settings.models.embedding.dim)
    except EmbeddingDimError as exc:
        print(f"向量维度不匹配：{exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    finally:
        probe.close()
