"""system 子模块。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from tracerag.eval.registry import (
    activate_config,
    create_config_version,
    list_config_versions,
)
from tracerag.onboarding.answers import Answers, InitError, collect_interactive, load_answers
from tracerag.onboarding.check import has_failure, run_checks
from tracerag.onboarding.check import render as render_health
from tracerag.onboarding.check import to_dict as checks_to_dict
from tracerag.onboarding.probe import align_dimension, apply_migrations, probe_embedding
from tracerag.onboarding.render import host_dsn, mask, render_all, write_all
from tracerag.store.db import connect
from tracerag.store.documents import (
    set_active_spec,
)
from tracerag.store.migrate import MigrationError, migrate
from tracerag.store.schema import EmbeddingDimError, set_embedding_dim

from ..common import _dsn, _dump, _mask_dsn, _settings


def _cmd_config_show(args: argparse.Namespace) -> int:
    settings = _settings(args)
    data = settings.model_dump(mode="json")
    data["database"]["dsn"] = _mask_dsn(data["database"]["dsn"])
    print(_dump(data))
    return 0

def _cmd_init(args: argparse.Namespace) -> int:
    """生成配置并校验环境：写文件 → 迁移 → 探测模型 → 对齐维度。"""
    root = Path(args.dir)
    try:
        if args.answers:
            answers = load_answers(Path(args.answers))
        elif args.yes:
            answers = Answers().resolve()
        else:
            answers = collect_interactive()
        files = render_all(answers, root=root)
    except InitError as exc:
        print(f"初始化失败：{exc}", file=sys.stderr)
        return 2

    if args.dry_run:
        for item in files:
            print(f"--- {item.path} ---")
            print(mask(item.content))
        print("dry-run：未写入任何文件")
        return 0

    try:
        for line in write_all(files, force=args.force):
            print(line)
    except FileExistsError as exc:
        print(f"未写入：{exc}", file=sys.stderr)
        return 1

    dsn = args.dsn or host_dsn(answers)
    try:
        applied = apply_migrations(dsn)
    except Exception as exc:  # noqa: BLE001
        print(f"迁移失败：{exc}", file=sys.stderr)
        return 1
    print("迁移：" + (f"已应用 {len(applied)} 个" if applied else "无待应用"))

    probe = probe_embedding(answers)
    print(("[ok] " if probe.ok else "[fail] ") + "模型探测：" + probe.detail)
    if not probe.ok:
        return 1

    ok, detail = align_dimension(dsn, answers.embedding_dim, fix=args.fix_dim)
    print(("[ok] " if ok else "[fail] ") + "维度对齐：" + detail)
    if not ok:
        return 1

    if answers.corpus:
        print(f"下一步：tracerag profile {answers.corpus}")
        print(f"        tracerag ingest {answers.corpus} --activate")
    else:
        print("下一步：tracerag profile <语料目录>，再 ingest --activate")
    return 0

def _cmd_migrate(args: argparse.Namespace) -> int:
    settings = _settings(args)
    dsn = _dsn(args, settings)
    migrations_dir = Path(args.dir) if args.dir else None
    try:
        applied = migrate(dsn, migrations_dir=migrations_dir, dry_run=args.dry_run)
    except MigrationError as exc:
        # 并发冲突或历史文件被改：给出可操作的说明，而不是抛栈
        print(f"迁移被拒绝：{exc}", file=sys.stderr)
        return 1
    if not applied:
        print("没有待应用的迁移")
    else:
        prefix = "待应用" if args.dry_run else "已应用"
        print(f"{prefix} {len(applied)} 个迁移：")
        for version in applied:
            print(f"  - {version}")
    return 0

def _cmd_db_set_embedding_dim(args: argparse.Namespace) -> int:
    """把向量列改成指定维度并重建 HNSW；安装期执行，一个库一个维度。"""
    settings = _settings(args)
    configured = settings.models.embedding.dim
    if not args.force and configured != args.dim:
        print(
            f"配置 models.embedding.dim={configured}，命令 --dim={args.dim}；"
            "两边不一致会建出一个用不上的库。确需强制请加 --force。",
            file=sys.stderr,
        )
        return 2
    with connect(_dsn(args, settings)) as conn:
        try:
            change = set_embedding_dim(
                conn,
                args.dim,
                drop_embeddings=args.drop_embeddings,
                dry_run=args.dry_run,
                hnsw_m=settings.retrieval.hnsw_m,
                hnsw_ef_construction=settings.retrieval.hnsw_ef_construction,
            )
        except EmbeddingDimError as exc:
            print(f"维度未变更：{exc}", file=sys.stderr)
            return 1
        conn.commit()
    for line in change.actions:
        print(line)
    if change.changed and not args.dry_run:
        print("下一步：tracerag ingest <语料路径> --activate（按新维度重建向量）")
    return 0

def _cmd_config_version(args: argparse.Namespace) -> int:
    settings = _settings(args)
    conn = connect(args.dsn or settings.database.dsn)
    command = getattr(args, "config_command", getattr(args, "action", ""))
    try:
        if command == "create":
            version = create_config_version(conn, settings)
            conn.commit()
            print(_dump({"version": version, "status": "draft"}))
        elif command == "activate":
            if not args.version:
                print(_dump({"error": "需要 --version"}))
                return 1
            ok = activate_config(conn, args.version)
            conn.commit()
            print(_dump({"activated": ok, "version": args.version}))
        else:
            print(_dump(list_config_versions(conn)))
    finally:
        conn.close()
    return 0

def _cmd_config_check(args: argparse.Namespace) -> int:
    """只读自检：配置 vs 真实环境；有 ❌ 时退出码 1。"""
    settings = _settings(args)
    if getattr(args, "dsn", None):
        settings = settings.model_copy(
            update={"database": settings.database.model_copy(update={"dsn": args.dsn})}
        )
    items = run_checks(settings, skip_models=args.skip_models)
    if args.json:
        print(_dump(checks_to_dict(items)))
    else:
        print(render_health(items))
    return 1 if has_failure(items) else 0

def _cmd_config_dispatch(args: argparse.Namespace) -> int:
    if args.config_command == "show":
        return _cmd_config_show(args)
    if args.config_command == "check":
        return _cmd_config_check(args)
    return _cmd_config_version(args)

def _cmd_activate_spec(args: argparse.Namespace) -> int:
    settings = _settings(args)
    dsn = _dsn(args, settings)
    with connect(dsn) as conn:
        set_active_spec(conn, args.spec_id)
        conn.commit()
    print(f"active_spec={args.spec_id}")
    return 0
