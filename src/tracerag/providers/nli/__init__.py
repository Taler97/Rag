"""NLI provider 工厂。"""

from __future__ import annotations

from tracerag.core.config import Settings
from tracerag.providers.nli.base import NliClient, NliLabel, NliResult
from tracerag.providers.nli.http_local import LocalHttpNli


def build_nli(settings: Settings) -> NliClient | None:
    cfg = settings.nli
    if cfg.provider in {"none", "off"}:
        return None
    if cfg.provider == "local":
        return LocalHttpNli(cfg.base_url, timeout=cfg.timeout_s)
    raise ValueError(f"暂不支持的 NLI provider: {cfg.provider}")


__all__ = ["NliClient", "NliLabel", "NliResult", "build_nli"]
