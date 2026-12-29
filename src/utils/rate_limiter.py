"""Per-route async rate-limit & cooldown helper."""

from __future__ import annotations

import asyncio
import time
from collections import defaultdict


class ChannelEditLimiter:
    """Guards Discord's strict 2 channel-edit calls per 10-minute rate limit (e.g. stats VCs)."""

    def __init__(self, min_interval_sec: float = 310.0) -> None:
        self.min_interval_sec = min_interval_sec
        self._last_edit: dict[int, float] = defaultdict(float)

    def can_edit(self, channel_id: int) -> bool:
        return (time.monotonic() - self._last_edit[channel_id]) >= self.min_interval_sec

    def mark_edited(self, channel_id: int) -> None:
        self._last_edit[channel_id] = time.monotonic()

    async def safe_sleep(self, delay_sec: float = 0.35) -> None:
        await asyncio.sleep(delay_sec)
