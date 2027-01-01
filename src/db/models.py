"""Complete relational SQLAlchemy 2.0 schema for OmniDiscord Bot."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utc_now() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    """Declarative base for all database models."""


class GuildSettings(Base):
    __tablename__ = "guilds"

    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    prefix: Mapped[str] = mapped_column(String(8), default="!")
    audit_log_channel_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    mod_log_channel_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    message_log_channel_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    voice_log_channel_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    member_log_channel_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    trusted_admin_role_ids_json: Mapped[str] = mapped_column(Text, default="[]")
    trusted_ai_role_ids_json: Mapped[str] = mapped_column(Text, default="[]")
    ai_allowed_channel_ids_json: Mapped[str] = mapped_column(Text, default="[]")
    ai_access_mode: Mapped[str] = mapped_column(String(32), default="all_members")
    require_confirm_for_operator: Mapped[bool] = mapped_column(Boolean, default=True)
    persona_preset: Mapped[str] = mapped_column(String(32), default="natural")
    profanity_mode: Mapped[str] = mapped_column(String(32), default="clean")
    custom_persona_prompt: Mapped[str] = mapped_column(Text, default="")
    welcome_channel_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    welcome_template: Mapped[str] = mapped_column(
        Text, default="Welcome to {server}, {mention}! You're member #{memberCount}."
    )
    goodbye_channel_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    goodbye_template: Mapped[str] = mapped_column(Text, default="{user} just left {server}.")
    join_autorole_ids_json: Mapped[str] = mapped_column(Text, default="[]")
    restore_roles_on_rejoin: Mapped[bool] = mapped_column(Boolean, default=False)
    boost_channel_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class GuildModule(Base):
    __tablename__ = "guild_modules"

    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    module_name: Mapped[str] = mapped_column(String(64), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    config_json: Mapped[str] = mapped_column(Text, default="{}")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class ConversationMessage(Base):
    __tablename__ = "conversation_memory"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True)
    channel_id: Mapped[int] = mapped_column(BigInteger, index=True)
    user_id: Mapped[int] = mapped_column(BigInteger)
    author_name: Mapped[str] = mapped_column(String(64))
    role: Mapped[str] = mapped_column(String(16))  # user | assistant
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class OperatorAuditLog(Base):
    __tablename__ = "operator_audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True)
    actor_user_id: Mapped[int] = mapped_column(BigInteger)
    prompt_text: Mapped[str] = mapped_column(Text)
    planned_tools_json: Mapped[str] = mapped_column(Text, default="[]")
    status: Mapped[str] = mapped_column(String(24), default="previewed")
    execution_results_json: Mapped[str] = mapped_column(Text, default="[]")
    snapshot_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class ServerSnapshot(Base):
    __tablename__ = "server_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True)
    audit_log_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    snapshot_type: Mapped[str] = mapped_column(String(32), default="pre_operator")
    label: Mapped[str] = mapped_column(String(128), default="")
    payload_json: Mapped[str] = mapped_column(Text)
    reverted: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class LevelConfig(Base):
    __tablename__ = "level_configs"

    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    xp_min: Mapped[int] = mapped_column(Integer, default=15)
    xp_max: Mapped[int] = mapped_column(Integer, default=25)
    cooldown_sec: Mapped[int] = mapped_column(Integer, default=60)
    min_message_chars: Mapped[int] = mapped_column(Integer, default=4)
    voice_xp_per_min: Mapped[int] = mapped_column(Integer, default=10)
    formula_base: Mapped[int] = mapped_column(Integer, default=50)
    formula_linear: Mapped[int] = mapped_column(Integer, default=100)
    formula_offset: Mapped[int] = mapped_column(Integer, default=100)
    stack_roles: Mapped[bool] = mapped_column(Boolean, default=True)
    announce_channel_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    announce_template: Mapped[str] = mapped_column(
        Text, default="GG {mention}, you just hit **Level {level}**!"
    )
    ignored_channel_ids_json: Mapped[str] = mapped_column(Text, default="[]")
    ignored_role_ids_json: Mapped[str] = mapped_column(Text, default="[]")
    role_multipliers_json: Mapped[str] = mapped_column(Text, default="{}")
    channel_multipliers_json: Mapped[str] = mapped_column(Text, default="{}")
    global_multiplier: Mapped[float] = mapped_column(Float, default=1.0)


class LevelReward(Base):
    __tablename__ = "level_rewards"
    __table_args__ = (UniqueConstraint("guild_id", "level_required", name="uq_guild_level_reward"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True)
    level_required: Mapped[int] = mapped_column(Integer)
    role_id: Mapped[int] = mapped_column(BigInteger)


class MemberLevel(Base):
    __tablename__ = "member_levels"

    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    total_xp: Mapped[int] = mapped_column(Integer, default=0)
    text_xp: Mapped[int] = mapped_column(Integer, default=0)
    voice_xp: Mapped[int] = mapped_column(Integer, default=0)
    level: Mapped[int] = mapped_column(Integer, default=0)
    messages_count: Mapped[int] = mapped_column(Integer, default=0)
    voice_minutes: Mapped[int] = mapped_column(Integer, default=0)
    last_xp_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rank_card_color: Mapped[str] = mapped_column(String(16), default="#5865F2")
    saved_role_ids_json: Mapped[str] = mapped_column(Text, default="[]")


class EconomyAccount(Base):
    __tablename__ = "economy_accounts"

    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    wallet: Mapped[int] = mapped_column(Integer, default=0)
    bank: Mapped[int] = mapped_column(Integer, default=0)
    daily_streak: Mapped[int] = mapped_column(Integer, default=0)
    last_daily_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_work_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ShopItem(Base):
    __tablename__ = "shop_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True)
    name: Mapped[str] = mapped_column(String(64))
    description: Mapped[str] = mapped_column(Text, default="")
    price: Mapped[int] = mapped_column(Integer)
    role_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    item_type: Mapped[str] = mapped_column(String(32), default="role")
    stock: Mapped[int] = mapped_column(Integer, default=-1)


class ModCase(Base):
    __tablename__ = "mod_cases"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True)
    case_number: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(24))
    target_user_id: Mapped[int] = mapped_column(BigInteger, index=True)
    moderator_user_id: Mapped[int] = mapped_column(BigInteger)
    reason: Mapped[str] = mapped_column(Text, default="No reason provided")
    duration_sec: Mapped[int | None] = mapped_column(Integer, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class EscalationRule(Base):
    __tablename__ = "escalation_rules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True)
    warn_threshold: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(24))  # timeout | kick | ban
    duration_sec: Mapped[int] = mapped_column(Integer, default=3600)


class TicketPanel(Base):
    __tablename__ = "ticket_panels"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True)
    channel_id: Mapped[int] = mapped_column(BigInteger)
    message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    title: Mapped[str] = mapped_column(String(128))
    description: Mapped[str] = mapped_column(Text)
    categories_json: Mapped[str] = mapped_column(Text, default="[]")
    staff_role_ids_json: Mapped[str] = mapped_column(Text, default="[]")
    transcript_channel_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    category_channel_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)


class Ticket(Base):
    __tablename__ = "tickets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True)
    channel_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    opener_user_id: Mapped[int] = mapped_column(BigInteger)
    claimed_by_user_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    category: Mapped[str] = mapped_column(String(64), default="Support")
    intake_answers_json: Mapped[str] = mapped_column(Text, default="{}")
    status: Mapped[str] = mapped_column(String(24), default="open")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class RoleMenu(Base):
    __tablename__ = "role_menus"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True)
    channel_id: Mapped[int] = mapped_column(BigInteger)
    message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    title: Mapped[str] = mapped_column(String(128), default="Choose Your Roles")
    mode: Mapped[str] = mapped_column(String(16), default="button")
    selection_type: Mapped[str] = mapped_column(String(16), default="multi")
    required_role_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    items_json: Mapped[str] = mapped_column(Text, default="[]")


class CustomTag(Base):
    __tablename__ = "tags"
    __table_args__ = (UniqueConstraint("guild_id", "name", name="uq_guild_tag_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True)
    name: Mapped[str] = mapped_column(String(64))
    content: Mapped[str] = mapped_column(Text)
    author_id: Mapped[int] = mapped_column(BigInteger)
    uses: Mapped[int] = mapped_column(Integer, default=0)


class AutoResponder(Base):
    __tablename__ = "auto_responders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True)
    trigger_pattern: Mapped[str] = mapped_column(String(256))
    match_type: Mapped[str] = mapped_column(String(16), default="contains")  # contains|exact|regex
    response_template: Mapped[str] = mapped_column(Text)
    cooldown_sec: Mapped[int] = mapped_column(Integer, default=10)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)


class InviteTracking(Base):
    __tablename__ = "invite_tracking"

    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    member_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    inviter_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    invite_code: Mapped[str] = mapped_column(String(32), default="unknown")
    is_fake_or_alt: Mapped[bool] = mapped_column(Boolean, default=False)
    left_server: Mapped[bool] = mapped_column(Boolean, default=False)
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class Birthday(Base):
    __tablename__ = "birthdays"

    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    month: Mapped[int] = mapped_column(Integer)
    day: Mapped[int] = mapped_column(Integer)
    timezone: Mapped[str] = mapped_column(String(64), default="UTC")
    last_celebrated_year: Mapped[int | None] = mapped_column(Integer, nullable=True)


class SocialFeed(Base):
    __tablename__ = "social_feeds"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True)
    platform: Mapped[str] = mapped_column(String(24))  # rss | youtube | github | reddit
    feed_url: Mapped[str] = mapped_column(Text)
    target_channel_id: Mapped[int] = mapped_column(BigInteger)
    last_entry_id: Mapped[str] = mapped_column(String(256), default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)


class Giveaway(Base):
    __tablename__ = "giveaways"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True)
    channel_id: Mapped[int] = mapped_column(BigInteger)
    message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    host_id: Mapped[int] = mapped_column(BigInteger)
    prize: Mapped[str] = mapped_column(String(256))
    winner_count: Mapped[int] = mapped_column(Integer, default=1)
    required_role_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    min_level: Mapped[int] = mapped_column(Integer, default=0)
    participants_json: Mapped[str] = mapped_column(Text, default="[]")
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended: Mapped[bool] = mapped_column(Boolean, default=False)


class StarboardPost(Base):
    __tablename__ = "starboard_posts"

    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    source_message_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    starboard_message_id: Mapped[int] = mapped_column(BigInteger)
    star_count: Mapped[int] = mapped_column(Integer, default=1)


class Suggestion(Base):
    __tablename__ = "suggestions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True)
    channel_id: Mapped[int] = mapped_column(BigInteger)
    message_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    author_id: Mapped[int] = mapped_column(BigInteger)
    content: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), default="pending")
    upvoters_json: Mapped[str] = mapped_column(Text, default="[]")
    downvoters_json: Mapped[str] = mapped_column(Text, default="[]")


class TempVoiceChannel(Base):
    __tablename__ = "temp_voice_channels"

    channel_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True)
    owner_id: Mapped[int] = mapped_column(BigInteger)
    lobby_channel_id: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class StickyMessage(Base):
    __tablename__ = "sticky_messages"

    channel_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True)
    last_message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    content: Mapped[str] = mapped_column(Text)
    message_interval: Mapped[int] = mapped_column(Integer, default=5)
    counter: Mapped[int] = mapped_column(Integer, default=0)


class ScheduledJob(Base):
    __tablename__ = "scheduled_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True)
    job_type: Mapped[str] = mapped_column(String(32))  # reminder | announcement | qotd | stats
    channel_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    user_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cron_expr: Mapped[str | None] = mapped_column(String(64), nullable=True)
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)


class AIUsageLog(Base):
    __tablename__ = "ai_usage_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True)
    user_id: Mapped[int] = mapped_column(BigInteger, index=True)
    provider: Mapped[str] = mapped_column(String(32))
    model: Mapped[str] = mapped_column(String(64))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    estimated_cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    blocked_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)


class ServerStyleProfile(Base):
    __tablename__ = "server_style_profiles"

    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    casing_style: Mapped[str] = mapped_column(String(24), default="mixed")  # lowercase|standard|mixed
    punctuation_style: Mapped[str] = mapped_column(String(24), default="light")  # minimal|light|standard
    avg_words: Mapped[float] = mapped_column(Float, default=8.0)
    top_slang_json: Mapped[str] = mapped_column(Text, default="[]")
    top_emotes_json: Mapped[str] = mapped_column(Text, default="[]")
    profanity_mode: Mapped[str] = mapped_column(String(32), default="clean")
    sample_count: Mapped[int] = mapped_column(Integer, default=0)
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class ServerWorkflow(Base):
    __tablename__ = "server_workflows"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True)
    name: Mapped[str] = mapped_column(String(128))
    trigger_type: Mapped[str] = mapped_column(String(48), index=True)
    conditions_json: Mapped[str] = mapped_column(Text, default="[]")
    actions_json: Mapped[str] = mapped_column(Text, default="[]")
    cooldown_sec: Mapped[int] = mapped_column(Integer, default=0)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class WorkflowRun(Base):
    __tablename__ = "workflow_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workflow_id: Mapped[int] = mapped_column(Integer, index=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True)
    trigger_user_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    status: Mapped[str] = mapped_column(String(24))
    details_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class ReputationLog(Base):
    __tablename__ = "reputation_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True)
    from_user_id: Mapped[int] = mapped_column(BigInteger)
    to_user_id: Mapped[int] = mapped_column(BigInteger, index=True)
    amount: Mapped[int] = mapped_column(Integer, default=1)
    reason: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class ForumRule(Base):
    __tablename__ = "forum_rules"

    channel_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True)
    auto_reply_checklist: Mapped[str] = mapped_column(Text, default="")
    solved_tag_name: Mapped[str] = mapped_column(String(64), default="Solved")
    lock_on_solve: Mapped[bool] = mapped_column(Boolean, default=True)
    auto_slowmode_threshold: Mapped[int] = mapped_column(Integer, default=0)


class ServerAnalyticsDaily(Base):
    __tablename__ = "server_analytics_daily"

    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    day_iso: Mapped[str] = mapped_column(String(10), primary_key=True)
    messages_count: Mapped[int] = mapped_column(Integer, default=0)
    joins_count: Mapped[int] = mapped_column(Integer, default=0)
    leaves_count: Mapped[int] = mapped_column(Integer, default=0)
    voice_minutes: Mapped[int] = mapped_column(Integer, default=0)
    channel_breakdown_json: Mapped[str] = mapped_column(Text, default="{}")


class DailyQuest(Base):
    __tablename__ = "daily_quests"

    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    day_iso: Mapped[str] = mapped_column(String(10), primary_key=True)
    quest_key: Mapped[str] = mapped_column(String(48), primary_key=True)
    progress: Mapped[int] = mapped_column(Integer, default=0)
    target: Mapped[int] = mapped_column(Integer, default=1)
    claimed: Mapped[bool] = mapped_column(Boolean, default=False)


class RpgProfile(Base):
    __tablename__ = "rpg_profiles"

    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    hp: Mapped[int] = mapped_column(Integer, default=100)
    power: Mapped[int] = mapped_column(Integer, default=10)
    pet_name: Mapped[str | None] = mapped_column(String(48), nullable=True)
    pet_level: Mapped[int] = mapped_column(Integer, default=1)
    inventory_json: Mapped[str] = mapped_column(Text, default="{}")
    wordle_streak: Mapped[int] = mapped_column(Integer, default=0)
    wordle_wins: Mapped[int] = mapped_column(Integer, default=0)
    last_adventure_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Achievement(Base):
    __tablename__ = "achievements"

    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    badge_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    unlocked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class SpeechConfig(Base):
    __tablename__ = "speech_configs"

    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tts_voice: Mapped[str] = mapped_column(String(64), default="en-US-BrianMultilingualNeural")
    bridge_text_channel_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    auto_transcribe_voice_notes: Mapped[bool] = mapped_column(Boolean, default=True)
    vc_voice_commands_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    pomodoro_channel_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)


class CountingState(Base):
    __tablename__ = "counting_states"

    channel_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True)
    mode: Mapped[str] = mapped_column(String(16), default="counting")  # counting | word_chain
    current_number: Mapped[int] = mapped_column(Integer, default=0)
    high_score: Mapped[int] = mapped_column(Integer, default=0)
    last_user_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    last_word: Mapped[str] = mapped_column(String(64), default="")
    save_tokens_json: Mapped[str] = mapped_column(Text, default="{}")
