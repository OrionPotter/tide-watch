#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""日志工具模块"""

import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

_logger_initialized = False


def _configure_stream_encoding(stream) -> None:
    reconfigure = getattr(stream, 'reconfigure', None)
    if reconfigure is None:
        return
    try:
        reconfigure(encoding='utf-8', errors='replace')
    except (OSError, ValueError):
        pass


def _build_file_handler(level: int, formatter: logging.Formatter) -> logging.Handler | None:
    log_file = os.getenv('TIDEWATCH_LOG_FILE', '').strip()
    if not log_file:
        return None
    try:
        path = Path(log_file).expanduser()
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            path,
            maxBytes=5 * 1024 * 1024,
            backupCount=3,
            encoding='utf-8',
        )
        handler.setLevel(level)
        handler.setFormatter(formatter)
        return handler
    except OSError as exc:
        logging.getLogger(__name__).warning('无法初始化日志文件 %s: %s', log_file, exc)
        return None


def setup_logger(name='tidewatch', level=logging.INFO):
    """设置日志配置"""
    global _logger_initialized

    if _logger_initialized:
        return logging.getLogger(name)

    root_logger = logging.getLogger()
    root_logger.setLevel(level)

    if root_logger.handlers:
        _logger_initialized = True
        return logging.getLogger(name)

    formatter = logging.Formatter(
        '%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S',
    )

    _configure_stream_encoding(sys.stderr)
    console_handler = logging.StreamHandler(sys.stderr)
    console_handler.setLevel(level)
    console_handler.setFormatter(formatter)
    root_logger.addHandler(console_handler)

    file_handler = _build_file_handler(level, formatter)
    if file_handler is not None:
        root_logger.addHandler(file_handler)

    _logger_initialized = True
    return logging.getLogger(name)


logger = setup_logger()


def get_logger(name=None):
    """获取logger实例"""
    if name:
        return logging.getLogger(name)
    return logger
