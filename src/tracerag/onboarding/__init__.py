"""初始化向导与配置自检。"""

from tracerag.onboarding.answers import (
    MODES,
    PROVIDERS,
    Answers,
    InitError,
    collect_interactive,
    load_answers,
)
from tracerag.onboarding.check import CheckItem, has_failure, run_checks
from tracerag.onboarding.check import render as render_checks
from tracerag.onboarding.check import to_dict as checks_to_dict
from tracerag.onboarding.probe import (
    DbState,
    ProbeResult,
    align_dimension,
    apply_migrations,
    probe_database,
    probe_embedding,
)
from tracerag.onboarding.render import (
    CONFIG_FILE,
    ENV_FILE,
    RenderedFile,
    host_dsn,
    mask,
    render_all,
    write_all,
)

__all__ = [
    "CONFIG_FILE",
    "ENV_FILE",
    "MODES",
    "PROVIDERS",
    "Answers",
    "CheckItem",
    "DbState",
    "InitError",
    "ProbeResult",
    "RenderedFile",
    "align_dimension",
    "apply_migrations",
    "checks_to_dict",
    "collect_interactive",
    "has_failure",
    "host_dsn",
    "load_answers",
    "mask",
    "probe_database",
    "probe_embedding",
    "render_all",
    "render_checks",
    "run_checks",
    "write_all",
]
