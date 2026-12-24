"""日志：按账户分文件，写入前过一遍脱敏过滤器。"""

from __future__ import annotations

import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path

_SECRET_PATTERNS = [
    re.compile(r"Bearer\s+[A-Za-z0-9._\-]{8,}", re.I),
    re.compile(r"refresh_token[=:\s]+\S+", re.I),
    re.compile(r"auth=Bearer\s+\S+", re.I),
    re.compile(r"(授权码|应用专用密码|password)[=:\s]+[A-Za-z0-9]{8,}", re.I),
]


class SecretFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:
            return True
        sanitized = message
        for pattern in _SECRET_PATTERNS:
            sanitized = pattern.sub("***", sanitized)
        if sanitized != message:
            record.msg = sanitized
            record.args = ()
        return True


def setup_logging(log_dir: Path, level: int = logging.INFO) -> logging.Logger:
    log_dir.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger("localmail")
    if root.handlers:
        return root

    root.setLevel(level)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s [%(name)s] %(message)s")

    console = logging.StreamHandler()
    console.setFormatter(fmt)
    console.addFilter(SecretFilter())
    root.addHandler(console)

    file_handler = RotatingFileHandler(
        log_dir / "app.log", maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(fmt)
    file_handler.addFilter(SecretFilter())
    root.addHandler(file_handler)
    return root


def account_logger(account_id: str) -> logging.Logger:
    return logging.getLogger(f"localmail.account.{account_id[:8]}")
