"""Per-user rate limits, daily quotas, and global cost circuit breaker."""

from __future__ import annotations

import time
from collections import defaultdict, deque
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from src.config import Settings
from src.db.models import AIUsageLog
from src.db.repository import get_daily_ai_totals, get_user_daily_ai_count


@dataclass(slots=True)
class BudgetCheckResult:
    allowed: bool
    reason: str = ""
    max_input_chars: int = 4000
    max_output_tokens: int = 900


# Conservative approximate USD per 1M tokens for circuit-breaker accounting
MODEL_COST_PER_1M: dict[str, tuple[float, float]] = {
    "ollama": (0.0, 0.0),
    "groq": (0.0, 0.0),
    "sambanova": (0.0, 0.0),
    "nvidia": (0.0, 0.0),
    "openrouter": (0.0, 0.0),
    "auto_free": (0.0, 0.0),
    "gemini": (0.0, 0.0),
    "openai": (0.50, 1.50),
    "anthropic": (1.00, 5.00),
}


def estimate_cost_usd(provider: str, input_tokens: int, output_tokens: int) -> float:
    if provider in {"ollama", "groq", "sambanova", "nvidia", "openrouter", "auto_free", "none"}:
        return 0.0
    in_rate, out_rate = MODEL_COST_PER_1M.get(provider, (1.0, 3.0))
    return (input_tokens / 1_000_000) * in_rate + (output_tokens / 1_000_000) * out_rate


class BudgetLimiter:
    """Enforces sliding-window cooldowns and daily token/USD caps."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._recent_calls: dict[tuple[int, int], deque[float]] = defaultdict(deque)

    async def check_and_prepare(
        self,
        session: AsyncSession,
        guild_id: int,
        user_id: int,
        is_privileged: bool,
        prompt_text: str,
    ) -> BudgetCheckResult:
        if not is_privileged:
            # 1. Input length cap for non-owners/non-admins
            if len(prompt_text) > self.settings.ai_max_public_input_chars:
                return BudgetCheckResult(
                    allowed=False,
                    reason=(
                        f"Keep it shorter — max {self.settings.ai_max_public_input_chars} characters "
                        "for regular chat."
                    ),
                )

            # 2. Per-minute sliding rate limit
            now = time.monotonic()
            bucket = self._recent_calls[(guild_id, user_id)]
            while bucket and (now - bucket[0]) > 60.0:
                bucket.popleft()
            if len(bucket) >= self.settings.ai_public_rate_limit_per_min:
                return BudgetCheckResult(
                    allowed=False,
                    reason="Slow down a bit — give it a minute before pinging me again.",
                )

            # 3. Per-user daily quota
            daily_count = await get_user_daily_ai_count(session, guild_id, user_id)
            if daily_count >= self.settings.ai_public_daily_limit_per_user:
                return BudgetCheckResult(
                    allowed=False,
                    reason="You hit your daily chat limit with me for today. Catch you tomorrow!",
                )
            bucket.append(now)

        # 4. Global daily token & USD budget circuit breaker
        if self.settings.ai_provider not in {"ollama", "none"}:
            total_tokens, total_usd = await get_daily_ai_totals(session)
            if self.settings.ai_daily_token_cap > 0 and total_tokens >= self.settings.ai_daily_token_cap:
                return BudgetCheckResult(
                    allowed=False,
                    reason="Daily AI token cap reached — AI replies are paused until reset (all other bot commands still work).",
                )
            if self.settings.ai_daily_budget_usd > 0 and total_usd >= self.settings.ai_daily_budget_usd:
                return BudgetCheckResult(
                    allowed=False,
                    reason="Daily AI spend budget reached — AI replies are paused until reset.",
                )

        if is_privileged:
            return BudgetCheckResult(allowed=True, max_input_chars=4000, max_output_tokens=1000)

        return BudgetCheckResult(
            allowed=True,
            max_input_chars=self.settings.ai_max_public_input_chars,
            max_output_tokens=self.settings.ai_max_public_output_tokens,
        )

    async def record_usage(
        self,
        session: AsyncSession,
        guild_id: int,
        user_id: int,
        provider: str,
        model: str,
        input_tokens: int,
        output_tokens: int,
        blocked_reason: str | None = None,
    ) -> None:
        cost = estimate_cost_usd(provider, input_tokens, output_tokens)
        session.add(
            AIUsageLog(
                guild_id=guild_id,
                user_id=user_id,
                provider=provider,
                model=model,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                estimated_cost_usd=cost,
                blocked_reason=blocked_reason,
            )
        )
        await session.flush()
