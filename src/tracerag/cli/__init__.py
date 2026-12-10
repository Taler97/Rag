"""命令行入口（拆分为包后保持 `tracerag.cli:main` 不变）。"""

from tracerag.cli.commands.eval import _generate_rgb_answer
from tracerag.cli.main import main

__all__ = ["_generate_rgb_answer", "main"]
