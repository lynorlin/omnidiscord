"""Shared utility helpers."""

from __future__ import annotations

import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path

from src.security.scrubber import SecretScrubber


def setup_logging(scrubber: SecretScrubber | None = None) -> logging.Logger:
    Path("logs").mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("omnidiscord")
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")

    class _ScrubFilter(logging.Filter):
        def filter(self, record: logging.LogRecord) -> bool:
            if scrubber is not None and isinstance(record.msg, str):
                record.msg = scrubber.scrub(record.msg)
            return True

    console = logging.StreamHandler()
    console.setFormatter(fmt)
    file_handler = RotatingFileHandler("logs/bot.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    file_handler.setFormatter(fmt)
    scrub_filter = _ScrubFilter()
    console.addFilter(scrub_filter)
    file_handler.addFilter(scrub_filter)
    logger.addHandler(console)
    logger.addHandler(file_handler)
    return logger


def parse_duration(raw: str) -> int | None:
    """Parse compact durations like '10m', '2h', '3d', '1w' into seconds."""
    match = re.fullmatch(r"\s*(\d+)\s*([smhdw])\s*", raw.lower())
    if not match:
        return None
    amount = int(match.group(1))
    unit = match.group(2)
    mult = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}[unit]
    return amount * mult
