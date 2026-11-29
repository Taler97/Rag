"""Eval / Autopilot Worker 的 M0 骨架。

M2 在这里接 APScheduler：抽样、judge、归因、shadow、canary 控制器。
"""

from __future__ import annotations

import logging
import time

logger = logging.getLogger("rag.eval")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logger.info("eval worker skeleton 已启动；M2 接入抽样与自迭代闭环")
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    main()
