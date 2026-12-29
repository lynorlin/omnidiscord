"""All 72 typed Pydantic tool schemas & central ToolDefinition registry."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, Field

RiskLevel = Literal["READ", "CONFIG", "CREATE", "MODIFY", "DESTRUCTIVE"]


# ---------------------------------------------------------------------------
# A. Categories & Channels (12)
# ---------------------------------------------------------------------------
class CreateCategoryArgs(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    private_for_role_names: list[str] = Field(default_factory=list)
    position: int | None = None


class CreateChannelArgs(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    channel_type: Literal["text", "voice", "forum", "stage", "announcement"] = "text"
    category_name_or_id: str | None = None
    topic: str | None = None
    slowmode_seconds: int = Field(default=0, ge=0, le=21600)
    nsfw: bool = False
    user_limit: int = Field(default=0, ge=0, le=99)
    private_for_role_names: list[str] = Field(default_factory=list)


class EditChannelArgs(BaseModel):
    channel_name_or_id: str
    new_name: str | None = None
    topic: str | None = None
    slowmode_seconds: int | None = Field(default=None, ge=0, le=21600)
    category_name_or_id: str | None = None
    nsfw: bool | None = None
    user_limit: int | None = Field(default=None, ge=0, le=99)


class DeleteChannelArgs(BaseModel):
    channel_name_or_id: str
    delete_children_if_category: bool = False
    reason: str = "Operator delete"


class CloneChannelArgs(BaseModel):
    channel_name_or_id: str
    new_name: str | None = None


class ReorderChannelsArgs(BaseModel):
    channel_names_or_ids: list[str] = Field(min_length=1)
    category_name_or_id: str | None = None


class SetChannelOverwritesArgs(BaseModel):
    channel_name_or_id: str
    target_role_or_user: str
    allow: list[str] = Field(default_factory=list)
    deny: list[str] = Field(default_factory=list)


class SyncChannelOverwritesArgs(BaseModel):
    channel_name_or_id: str


class LockUnlockChannelArgs(BaseModel):
    channel_name_or_id: str
    target_role: str = "@everyone"
    reason: str = "Operator channel lock update"


class CreateThreadArgs(BaseModel):
    channel_name_or_id: str
    name: str = Field(min_length=1, max_length=100)
    starter_message: str = ""
    private: bool = False
    auto_archive_minutes: Literal[60, 1440, 4320, 10080] = 1440


class ArchiveOrLockThreadArgs(BaseModel):
    thread_id_or_name: str
    archived: bool = True
    locked: bool = False


# ---------------------------------------------------------------------------
# B. Roles & Members (10)
# ---------------------------------------------------------------------------
class CreateRoleArgs(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    color_hex: str = "#5865F2"
    hoist: bool = False
    mentionable: bool = False
    permissions: list[str] = Field(default_factory=list)


class EditRoleArgs(BaseModel):
    role_name_or_id: str
    new_name: str | None = None
    color_hex: str | None = None
    hoist: bool | None = None
    mentionable: bool | None = None
    grant_permissions: list[str] = Field(default_factory=list)
    revoke_permissions: list[str] = Field(default_factory=list)


class DeleteRoleArgs(BaseModel):
    role_name_or_id: str
    reason: str = "Operator delete"


class ReorderRolesArgs(BaseModel):
    role_names_or_ids_top_to_bottom: list[str] = Field(min_length=1)


class MemberRoleArgs(BaseModel):
    user_id_or_name: str
    role_name_or_id: str


class BulkRoleActionArgs(BaseModel):
    action: Literal["add", "remove"] = "add"
    role_name_or_id: str
    filter_type: Literal["all_humans", "all_bots", "has_role", "min_level"] = "all_humans"
    filter_value: str | int | None = None


class SetNicknameArgs(BaseModel):
    user_id_or_name: str
    nickname: str = ""


class CreateRoleMenuArgs(BaseModel):
    channel_name_or_id: str
    title: str = "Choose Your Roles"
    mode: Literal["button", "select"] = "button"
    selection_type: Literal["multi", "single"] = "multi"
    role_names_or_ids: list[str] = Field(min_length=1, max_length=25)


class ConfigureVerificationGateArgs(BaseModel):
    channel_name_or_id: str
    verified_role_name_or_id: str
    unverified_role_name_or_id: str | None = None
    prompt_text: str = "Click Verify below to accept the server rules and unlock all channels."


# ---------------------------------------------------------------------------
# C. Messaging & Native Polls (5)
# ---------------------------------------------------------------------------
class SendMessageArgs(BaseModel):
    channel_name_or_id: str
    content: str = Field(min_length=1, max_length=2000)
    pin: bool = False


class SendComponentsV2CardArgs(BaseModel):
    channel_name_or_id: str
    title: str
    body: str
    accent_hex: str = "#5865F2"


class EditBotMessageArgs(BaseModel):
    channel_name_or_id: str
    message_id: str
    new_content: str = Field(min_length=1, max_length=2000)


class PinOrUnpinMessageArgs(BaseModel):
    channel_name_or_id: str
    message_id: str
    pin: bool = True


class CreateNativePollArgs(BaseModel):
    channel_name_or_id: str
    question: str = Field(min_length=1, max_length=300)
    options: list[str] = Field(min_length=2, max_length=10)
    duration_hours: int = Field(default=24, ge=1, le=768)
    allow_multiselect: bool = False


# ---------------------------------------------------------------------------
# D. Moderation & Anti-Raid (7)
# ---------------------------------------------------------------------------
class WarnMemberArgs(BaseModel):
    user_id_or_name: str
    reason: str = "Rule violation"


class TimeoutMemberArgs(BaseModel):
    user_id_or_name: str
    duration_minutes: int = Field(default=10, ge=0, le=40320)
    reason: str = "Moderator timeout"


class KickOrBanArgs(BaseModel):
    user_id_or_name: str
    reason: str = "Moderator action"
    delete_message_days: int = Field(default=0, ge=0, le=7)


class UnbanMemberArgs(BaseModel):
    user_id: str
    reason: str = "Unbanned by operator"


class PurgeMessagesArgs(BaseModel):
    channel_name_or_id: str
    limit: int = Field(default=25, ge=1, le=100)
    filter_mode: Literal["all", "bots_only", "links_only", "contains_text", "by_user"] = "all"
    filter_value: str | None = None


class ToggleServerLockdownArgs(BaseModel):
    locked: bool
    reason: str = "Emergency raid lockdown"


# ---------------------------------------------------------------------------
# E. Server Settings, AutoMod & Events (7)
# ---------------------------------------------------------------------------
class EditServerSettingsArgs(BaseModel):
    name: str | None = None
    verification_level: Literal["none", "low", "medium", "high", "highest"] | None = None
    afk_timeout_seconds: int | None = None


class EditBotGuildProfileArgs(BaseModel):
    nickname: str | None = None
    persona_preset: Literal["natural", "chill", "mirror", "professional", "custom"] | None = None
    profanity_mode: Literal["clean", "casual_slang", "unfiltered_vibe"] | None = None


class CreateAutomodRuleArgs(BaseModel):
    name: str
    keywords: list[str] = Field(default_factory=list)
    block_invites: bool = False
    mention_limit: int | None = Field(default=None, ge=1, le=50)
    timeout_seconds: int = Field(default=60, ge=0, le=2419200)


class EditAutomodRuleArgs(BaseModel):
    rule_name_or_id: str
    enabled: bool | None = None
    keywords: list[str] | None = None


class DeleteAutomodRuleArgs(BaseModel):
    rule_name_or_id: str


class CreateScheduledEventArgs(BaseModel):
    name: str
    description: str = ""
    start_in_minutes: int = Field(default=60, ge=5, le=43200)
    duration_minutes: int = Field(default=60, ge=15, le=1440)
    voice_channel_name_or_id: str | None = None
    location: str | None = None


class ManageWebhookOrInviteArgs(BaseModel):
    action: Literal["create_webhook", "delete_webhook", "create_invite", "revoke_invite"]
    channel_name_or_id: str | None = None
    name_or_code: str = "OmniHook"
    max_uses: int = Field(default=0, ge=0, le=100)


# ---------------------------------------------------------------------------
# F. Workflows, Blueprints & Module Configs (17)
# ---------------------------------------------------------------------------
class CreateWorkflowArgs(BaseModel):
    name: str
    trigger_type: str
    conditions: list[dict[str, Any]] = Field(default_factory=list)
    actions: list[dict[str, Any]] = Field(min_length=1)
    cooldown_sec: int = Field(default=0, ge=0)


class WorkflowToggleDeleteArgs(BaseModel):
    workflow_id_or_name: str
    enabled: bool = True


class EmptyArgs(BaseModel):
    pass


class ApplyServerBlueprintArgs(BaseModel):
    blueprint_name: Literal["gaming", "creator", "coding_support", "hangout", "friends_private"]


class ConfigureAutoSlowmodeArgs(BaseModel):
    channel_name_or_id: str
    messages_per_10s_threshold: int = Field(default=15, ge=5, le=200)
    solved_tag_name: str = "Solved"


class ConfigureForumTagsArgs(BaseModel):
    forum_channel_name_or_id: str
    tag_names: list[str] = Field(min_length=1, max_length=20)
    auto_reply_checklist: str = ""


class ConfigureAutoThreadArgs(BaseModel):
    channel_name_or_id: str
    enabled: bool = True
    thread_prefix: str = "Discussion"


class ConfigureAuditLogRoutesArgs(BaseModel):
    audit_log_channel: str | None = None
    mod_log_channel: str | None = None
    message_log_channel: str | None = None
    voice_log_channel: str | None = None
    member_log_channel: str | None = None


class CreateCustomTagArgs(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    content: str = Field(min_length=1, max_length=2000)


class CreateAutoResponderArgs(BaseModel):
    trigger_pattern: str = Field(min_length=1, max_length=256)
    match_type: Literal["contains", "exact", "regex"] = "contains"
    response_template: str = Field(min_length=1, max_length=2000)
    cooldown_sec: int = Field(default=10, ge=0, le=3600)


class ConfigureSocialFeedArgs(BaseModel):
    platform: Literal["rss", "youtube", "github", "reddit"]
    feed_url: str
    target_channel_name_or_id: str


class ConfigureInviteTrackerArgs(BaseModel):
    enabled: bool = True
    log_channel_name_or_id: str | None = None


class ConfigureBirthdaysArgs(BaseModel):
    enabled: bool = True
    announce_channel_name_or_id: str | None = None
    birthday_role_name_or_id: str | None = None


class ConfigureCountingChannelArgs(BaseModel):
    channel_name_or_id: str
    mode: Literal["counting", "word_chain"] = "counting"


class RunSecurityHardeningArgs(BaseModel):
    revoke_everyone_dangerous_overwrites: bool = True


class ExportServerAnalyticsArgs(BaseModel):
    days: int = Field(default=7, ge=1, le=90)


# ---------------------------------------------------------------------------
# G. Speech, Solo Engagement & Retention (7)
# ---------------------------------------------------------------------------
class SpeakInVCArgs(BaseModel):
    voice_channel_name_or_id: str | None = None
    text: str = Field(min_length=1, max_length=500)
    voice_name: str | None = None


class ConfigureTTSBridgeArgs(BaseModel):
    bridge_text_channel_name_or_id: str | None = None
    voice_name: str = "en-US-AndrewNeural"


class ConfigureVoiceNoteTranscriberArgs(BaseModel):
    enabled: bool = True


class ConfigureDeadChatReviverArgs(BaseModel):
    channel_name_or_id: str
    idle_minutes: int = Field(default=180, ge=15, le=1440)
    enabled: bool = True


class ConfigureQuestsAndRPGArgs(BaseModel):
    enabled: bool = True
    quest_coin_bonus: int = Field(default=150, ge=10, le=5000)


class SpawnMysteryCrateArgs(BaseModel):
    channel_name_or_id: str
    coin_reward: int = Field(default=120, ge=10, le=5000)
    xp_reward: int = Field(default=80, ge=10, le=2000)


class ConfigurePomodoroVCArgs(BaseModel):
    voice_channel_name_or_id: str
    focus_minutes: int = Field(default=25, ge=5, le=90)
    break_minutes: int = Field(default=5, ge=1, le=30)


# ---------------------------------------------------------------------------
# H. System Self-Repair, Feature Toggles & Rollback (7)
# ---------------------------------------------------------------------------
class ToggleFeatureModuleArgs(BaseModel):
    module_name: str
    enabled: bool


class ApplyFeaturePresetArgs(BaseModel):
    preset_name: Literal[
        "starter_essentials",
        "gaming_community",
        "creator_streamer",
        "coding_support",
        "full_suite",
    ]


class UpdateLevelConfigArgs(BaseModel):
    xp_min: int | None = Field(default=None, ge=1, le=500)
    xp_max: int | None = Field(default=None, ge=1, le=500)
    cooldown_sec: int | None = Field(default=None, ge=0, le=3600)
    voice_xp_per_min: int | None = Field(default=None, ge=0, le=200)
    stack_roles: bool | None = None
    global_multiplier: float | None = Field(default=None, ge=0.1, le=10.0)
    announce_channel_name_or_id: str | None = None


class SetLevelRewardArgs(BaseModel):
    level_required: int = Field(ge=1, le=500)
    role_name_or_id: str


class FixLevelRolesArgs(BaseModel):
    remove_unearned: bool = False


class RecalculateLevelsArgs(BaseModel):
    sync_roles_after: bool = True


class UndoSnapshotArgs(BaseModel):
    snapshot_id: int | None = None


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: str
    schema: type[BaseModel]
    risk: RiskLevel
    required_perms: tuple[str, ...]
    description: str


TOOL_SPECS: tuple[ToolSpec, ...] = (
    # A. Categories & Channels (12)
    ToolSpec("create_category", CreateCategoryArgs, "CREATE", ("manage_channels",), "Create a new channel category."),
    ToolSpec("create_channel", CreateChannelArgs, "CREATE", ("manage_channels",), "Create text/voice/forum/stage/announcement channel."),
    ToolSpec("edit_channel", EditChannelArgs, "MODIFY", ("manage_channels",), "Rename, move, or update settings on a channel."),
    ToolSpec("delete_channel", DeleteChannelArgs, "DESTRUCTIVE", ("manage_channels",), "Delete a channel or category."),
    ToolSpec("clone_channel", CloneChannelArgs, "CREATE", ("manage_channels",), "Clone an existing channel with overwrites."),
    ToolSpec("reorder_channels", ReorderChannelsArgs, "MODIFY", ("manage_channels",), "Reorder channel positions."),
    ToolSpec("set_channel_overwrites", SetChannelOverwritesArgs, "MODIFY", ("manage_channels", "manage_roles"), "Update role/user channel permissions."),
    ToolSpec("sync_channel_overwrites", SyncChannelOverwritesArgs, "MODIFY", ("manage_channels",), "Sync channel permissions to parent category."),
    ToolSpec("lock_channel", LockUnlockChannelArgs, "MODIFY", ("manage_channels", "manage_roles"), "Lock a channel from sending/connecting."),
    ToolSpec("unlock_channel", LockUnlockChannelArgs, "MODIFY", ("manage_channels", "manage_roles"), "Unlock a channel."),
    ToolSpec("create_thread", CreateThreadArgs, "CREATE", ("create_public_threads",), "Create a public or private thread."),
    ToolSpec("archive_or_lock_thread", ArchiveOrLockThreadArgs, "MODIFY", ("manage_threads",), "Archive or lock a thread."),
    # B. Roles & Members (10)
    ToolSpec("create_role", CreateRoleArgs, "CREATE", ("manage_roles",), "Create a new server role."),
    ToolSpec("edit_role", EditRoleArgs, "MODIFY", ("manage_roles",), "Edit role name, color, hoist, or permissions."),
    ToolSpec("delete_role", DeleteRoleArgs, "DESTRUCTIVE", ("manage_roles",), "Delete a server role."),
    ToolSpec("reorder_roles", ReorderRolesArgs, "MODIFY", ("manage_roles",), "Reorder roles below the bot's top role."),
    ToolSpec("assign_role", MemberRoleArgs, "MODIFY", ("manage_roles",), "Assign a role to a member."),
    ToolSpec("remove_role", MemberRoleArgs, "MODIFY", ("manage_roles",), "Remove a role from a member."),
    ToolSpec("bulk_role_action", BulkRoleActionArgs, "MODIFY", ("manage_roles",), "Bulk assign or remove a role across filtered members."),
    ToolSpec("set_nickname", SetNicknameArgs, "MODIFY", ("manage_nicknames",), "Change a member's server nickname."),
    ToolSpec("create_role_menu", CreateRoleMenuArgs, "CREATE", ("manage_roles", "send_messages"), "Post an interactive Button/Select role menu."),
    ToolSpec("configure_verification_gate", ConfigureVerificationGateArgs, "CREATE", ("manage_roles", "send_messages"), "Post a verification gate button."),
    # C. Messaging & Polls (5)
    ToolSpec("send_message", SendMessageArgs, "CREATE", ("send_messages",), "Send a message (and optionally pin it)."),
    ToolSpec("send_components_v2_card", SendComponentsV2CardArgs, "CREATE", ("send_messages",), "Send a modern Components V2 container card."),
    ToolSpec("edit_bot_message", EditBotMessageArgs, "MODIFY", ("send_messages",), "Edit a message sent by this bot."),
    ToolSpec("pin_or_unpin_message", PinOrUnpinMessageArgs, "MODIFY", ("manage_messages",), "Pin or unpin a message."),
    ToolSpec("create_native_poll", CreateNativePollArgs, "CREATE", ("send_messages", "send_polls"), "Create a native Discord Poll."),
    # D. Moderation & Anti-Raid (7)
    ToolSpec("warn_member", WarnMemberArgs, "MODIFY", (), "Issue and log a member warning."),
    ToolSpec("timeout_member", TimeoutMemberArgs, "MODIFY", ("moderate_members",), "Apply or clear a member timeout."),
    ToolSpec("kick_member", KickOrBanArgs, "DESTRUCTIVE", ("kick_members",), "Kick a member from the server."),
    ToolSpec("ban_member", KickOrBanArgs, "DESTRUCTIVE", ("ban_members",), "Ban a member from the server."),
    ToolSpec("unban_member", UnbanMemberArgs, "MODIFY", ("ban_members",), "Unban a user ID."),
    ToolSpec("purge_messages", PurgeMessagesArgs, "DESTRUCTIVE", ("manage_messages",), "Bulk delete filtered messages in a channel."),
    ToolSpec("toggle_server_lockdown", ToggleServerLockdownArgs, "DESTRUCTIVE", ("manage_channels",), "Lock or unlock public text channels."),
    # E. Server Settings, AutoMod & Events (7)
    ToolSpec("edit_server_settings", EditServerSettingsArgs, "MODIFY", ("manage_guild",), "Edit server name, verification level, or AFK timeout."),
    ToolSpec("edit_bot_guild_profile", EditBotGuildProfileArgs, "CONFIG", ("change_nickname",), "Update bot nickname, persona, or language mode."),
    ToolSpec("create_automod_rule", CreateAutomodRuleArgs, "CREATE", ("manage_guild",), "Create a native Discord AutoMod rule."),
    ToolSpec("edit_automod_rule", EditAutomodRuleArgs, "MODIFY", ("manage_guild",), "Enable/disable or update an AutoMod rule."),
    ToolSpec("delete_automod_rule", DeleteAutomodRuleArgs, "DESTRUCTIVE", ("manage_guild",), "Delete an AutoMod rule."),
    ToolSpec("create_scheduled_event", CreateScheduledEventArgs, "CREATE", ("manage_events",), "Create a Discord Scheduled Event."),
    ToolSpec("manage_webhook_or_invite", ManageWebhookOrInviteArgs, "MODIFY", ("manage_webhooks",), "Create/delete a webhook or invite."),
    # F. Workflows, Blueprints & Configs (17)
    ToolSpec("create_workflow", CreateWorkflowArgs, "CONFIG", (), "Create an automated Trigger -> Condition -> Action workflow."),
    ToolSpec("toggle_workflow", WorkflowToggleDeleteArgs, "CONFIG", (), "Enable or pause a server workflow."),
    ToolSpec("delete_workflow", WorkflowToggleDeleteArgs, "DESTRUCTIVE", (), "Delete a server workflow."),
    ToolSpec("list_workflows", EmptyArgs, "READ", (), "List active workflows in this server."),
    ToolSpec("apply_server_blueprint", ApplyServerBlueprintArgs, "CREATE", ("manage_channels", "manage_roles"), "Create a full server layout from a blueprint."),
    ToolSpec("configure_auto_slowmode", ConfigureAutoSlowmodeArgs, "CONFIG", (), "Configure auto-slowmode thresholds for a channel."),
    ToolSpec("configure_forum_tags", ConfigureForumTagsArgs, "CONFIG", ("manage_channels",), "Configure forum tags and helper checklist."),
    ToolSpec("configure_auto_thread", ConfigureAutoThreadArgs, "CONFIG", (), "Auto-create discussion threads on channel posts."),
    ToolSpec("configure_audit_log_routes", ConfigureAuditLogRoutesArgs, "CONFIG", (), "Set channels for audit/mod/message/voice/member logs."),
    ToolSpec("create_custom_tag", CreateCustomTagArgs, "CONFIG", (), "Create or update a `/tag` snippet."),
    ToolSpec("create_auto_responder", CreateAutoResponderArgs, "CONFIG", (), "Create a keyword/regex auto-responder."),
    ToolSpec("configure_social_feed", ConfigureSocialFeedArgs, "CONFIG", (), "Subscribe a channel to YouTube/Twitch/GitHub/Reddit/RSS."),
    ToolSpec("configure_invite_tracker", ConfigureInviteTrackerArgs, "CONFIG", (), "Enable/configure invite & alt tracking."),
    ToolSpec("configure_birthdays", ConfigureBirthdaysArgs, "CONFIG", (), "Configure birthday announcements & role."),
    ToolSpec("configure_counting_channel", ConfigureCountingChannelArgs, "CONFIG", (), "Set up a Counting or Word-Chain channel."),
    ToolSpec("run_security_hardening", RunSecurityHardeningArgs, "MODIFY", ("manage_channels",), "Fix @everyone channel permission leaks."),
    ToolSpec("export_server_analytics", ExportServerAnalyticsArgs, "READ", (), "Generate server activity summary."),
    # G. Speech, Solo Engagement & Retention (7)
    ToolSpec("speak_in_vc", SpeakInVCArgs, "MODIFY", ("connect", "speak"), "Speak text aloud inside a voice channel via TTS."),
    ToolSpec("configure_tts_bridge", ConfigureTTSBridgeArgs, "CONFIG", (), "Set the No-Mic VC TTS bridge channel & voice."),
    ToolSpec("configure_voice_note_transcriber", ConfigureVoiceNoteTranscriberArgs, "CONFIG", (), "Enable/disable automatic voice-note transcription."),
    ToolSpec("configure_dead_chat_reviver", ConfigureDeadChatReviverArgs, "CONFIG", (), "Configure dead-chat revival prompts when chat is idle."),
    ToolSpec("configure_quests_and_rpg", ConfigureQuestsAndRPGArgs, "CONFIG", (), "Configure daily quests and idle RPG rewards."),
    ToolSpec("spawn_mystery_crate", SpawnMysteryCrateArgs, "CREATE", ("send_messages",), "Drop an interactive Mystery Loot Crate in chat."),
    ToolSpec("configure_pomodoro_vc", ConfigurePomodoroVCArgs, "CONFIG", (), "Configure study/focus Pomodoro voice announcements."),
    # H. System Self-Repair, Feature Toggles & Rollback (7)
    ToolSpec("toggle_feature_module", ToggleFeatureModuleArgs, "CONFIG", (), "Enable or disable any of the 27 feature modules."),
    ToolSpec("apply_feature_preset", ApplyFeaturePresetArgs, "CONFIG", (), "Apply a one-click server feature preset."),
    ToolSpec("update_level_config", UpdateLevelConfigArgs, "CONFIG", (), "Update XP rates, cooldowns, voice XP, or multipliers."),
    ToolSpec("set_level_reward", SetLevelRewardArgs, "CONFIG", (), "Map a level milestone to a Discord role."),
    ToolSpec("fix_level_roles", FixLevelRolesArgs, "MODIFY", ("manage_roles",), "Sync missing/outdated level reward roles across members."),
    ToolSpec("recalculate_all_levels", RecalculateLevelsArgs, "MODIFY", ("manage_roles",), "Recalculate all member levels from XP and sync roles."),
    ToolSpec("undo_last_snapshot", UndoSnapshotArgs, "MODIFY", ("manage_channels", "manage_roles"), "Revert the last operator plan using its snapshot."),
)

TOOL_MAP: dict[str, ToolSpec] = {spec.name: spec for spec in TOOL_SPECS}


def _compact_tool_args(schema_cls: type[BaseModel]) -> dict[str, str]:
    """Produce ultra-compact {field: type} signatures to cut LLM input tokens by ~70%."""
    raw = schema_cls.model_json_schema()
    props = raw.get("properties") or {}
    req = set(raw.get("required") or [])
    out: dict[str, str] = {}
    for fname, meta in props.items():
        if "enum" in meta:
            t = "|".join(str(v) for v in meta["enum"][:6])
        elif "anyOf" in meta:
            t = "|".join(str(x.get("type", "any")) for x in meta["anyOf"] if x.get("type") != "null") or "any"
        else:
            t = str(meta.get("type", "any"))
        out[fname] = f"{t}{'*' if fname in req else ''}"
    return out


CORE_OPERATOR_TOOLS: frozenset[str] = frozenset(
    {
        "create_category",
        "create_channel",
        "edit_channel",
        "delete_channel",
        "reorder_channels",
        "set_channel_overwrites",
        "create_role",
        "edit_role",
        "delete_role",
        "assign_role",
        "update_level_config",
        "set_level_reward",
        "fix_level_roles",
        "undo_last_snapshot",
    }
)


def export_tool_schemas_for_llm(instruction: str | None = None, limit: int = 22) -> list[dict[str, Any]]:
    """Export compact tool schemas; if instruction is given, select only the most relevant tools."""
    selected = list(TOOL_SPECS)
    if instruction:
        tokens = {w.strip(".,!?@#").lower() for w in instruction.split() if len(w) >= 2}
        scored: list[tuple[int, ToolSpec]] = []
        for spec in TOOL_SPECS:
            haystack = f"{spec.name.replace('_', ' ')} {spec.description}".lower()
            score = sum(3 if tok in spec.name else (1 if tok in haystack else 0) for tok in tokens)
            if spec.name in CORE_OPERATOR_TOOLS:
                score += 1
            scored.append((score, spec))
        scored.sort(key=lambda item: item[0], reverse=True)
        selected = [spec for _, spec in scored[:limit]]

    return [
        {
            "name": spec.name,
            "risk": spec.risk,
            "desc": spec.description,
            "args": _compact_tool_args(spec.schema),
        }
        for spec in selected
    ]
