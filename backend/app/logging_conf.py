"""结构化日志配置（P7）。

统一根日志器的级别与格式；级别由环境变量 LOG_LEVEL 控制（默认 INFO）。
业务代码用 logging.getLogger(__name__) 取子日志器，自动继承此处配置。
"""

from __future__ import annotations

import logging
import os

LOG_FORMAT = "%(asctime)s %(levelname)s [%(name)s] %(message)s"


def configure_logging() -> None:
    level_name = os.getenv("LOG_LEVEL", "INFO").upper()
    level = getattr(logging, level_name, logging.INFO)
    logging.basicConfig(level=level, format=LOG_FORMAT)
