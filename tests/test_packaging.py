"""打包卫生：sdist 只能带构建与安装需要的目录。

这一条是被真事故推出来的：`.local/`（含 DSN 与 API key）和 `resource.md`
只写在 `.git/info/exclude`（仅本地生效），打包工具读不到，于是 118 MB 的私有
数据被塞进了 sdist——PyPI 单文件上限 100 MB，而且会把凭据公开出去。
"""

from __future__ import annotations

import tomllib
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def _pyproject() -> dict:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))


def test_sdist_uses_allowlist() -> None:
    include = _pyproject()["tool"]["hatch"]["build"]["targets"]["sdist"]["include"]

    assert "/src" in include
    assert "/migrations" in include, "sdist 缺 migrations 会导致从源码包构建失败"
    # 白名单里出现仓库根，等于回到"把整个目录打进去"
    assert "/" not in include
    assert not any(item.startswith("/.") for item in include)


def test_wheel_force_includes_migrations() -> None:
    force = _pyproject()["tool"]["hatch"]["build"]["targets"]["wheel"]["force-include"]

    assert force["migrations"] == "tracerag/migrations"


def test_wheel_packages_only_the_package() -> None:
    wheel = _pyproject()["tool"]["hatch"]["build"]["targets"]["wheel"]

    assert wheel["packages"] == ["src/tracerag"]


def test_readme_images_are_absolute() -> None:
    """PyPI 页面不解析相对路径：相对图片会显示成裂图。"""
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    relative = [
        line.strip()
        for line in readme.splitlines()
        if line.lstrip().startswith("![") and "](docs/" in line
    ]

    assert not relative, f"README 里有相对图片路径：{relative}"


def test_compose_and_env_are_valid_yaml() -> None:
    for name in ("docker-compose.yml", "docker-compose.demo.yml"):
        assert yaml.safe_load((ROOT / name).read_text(encoding="utf-8"))
