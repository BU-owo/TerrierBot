from __future__ import annotations

import json
import os
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import discord


class LogChannels:
    """Channel IDs for TerrierBot's logging layout. Import these instead of
    hardcoding IDs in individual cogs."""
    JOIN_LEAVE = 1441888109359796275
    MEMBER = 1441888363639603340
    SERVER = 1441888428735070400
    MOD = 1441889164898341098
    MESSAGE = 1441888579147141170
    # Consolidated "mod queue" — every flow that posts something for a mod to
    # review/act on (warn appeals, ban appeals, politics applications, snitch
    # reports, the scam-hash confirm prompt) posts the request here. Once a
    # mod decides, a permanent record of that decision goes to MOD above.
    QUEUE = 1541936565151080519
    # Plain-text, non-embed one-liner announcements ("X has been banned.")
    # posted alongside the richer MOD embed above whenever a ban happens —
    # a separate, lower-detail public channel.
    ANNOUNCE = 1470061524394709083
    # "OwO Doomer" — bot error/crash alerts (bot.py) and boost-role
    # announcements (roleboostCog) both post here.
    DOOMER = 1441925119202164886


# Mod role ID — several cogs previously redefined this constant locally with
# the same value; import it from here instead of re-declaring it.
MOD_ROLE_ID = 1402095379935395934

# Junior Mod — a limited-permission mod tier. Holders can: timeout (capped at
# 1 day, unlike full mods' 28-day max — see timeoutCog.py), purge/delete
# messages, kickpolitics, pollee, unserious, and hardmute. They do NOT get
# untimeout, unmute, ban/kick, warnings, lockdown, or anything else gated on
# MOD_ROLE_ID alone — each of those cogs' checks were left untouched.
JUNIOR_MOD_ROLE_ID = 1550898521144827924


# Terrier Hub — the only guild these logging cogs should report activity
# for. TerrierBot is also a member of a separate appeals server (see
# appealServerCog.py), and every LogChannels.* channel above lives in this
# guild only — guild-scoped listeners must guard on this ID so activity
# from the appeals server doesn't get logged into Terrier Hub's channels.
MAIN_GUILD_ID = 1396541818245484665
APPEALS_GUILD_ID = 1541626494122598491


# ── Guild lockdown ───────────────────────────────────────────────────────────
# TerrierBot is fully featured ONLY in these guilds. Everywhere else (any other
# server it gets added to) it fails closed: only EXTERNAL_ALLOWED_COMMANDS run,
# no cog listener sees the guild's events, no other components/modals work, and
# background tasks don't touch it. DMs are not a guild and are unaffected.
# Enforcement lives in bot.py (dispatch, process_commands, the command tree's
# interaction_check, and the INTERACTION_CREATE guard); nothing per-cog is
# needed for a new cog to be blocked outside these guilds.
PROTECTED_GUILD_IDS: frozenset[int] = frozenset({MAIN_GUILD_ID, APPEALS_GUILD_ID})

# Root command names (prefix and slash forms) allowed outside PROTECTED_GUILD_IDS.
EXTERNAL_ALLOWED_COMMANDS: frozenset[str] = frozenset({
    "mbta", "mbtgay", "mburgta", "mbeerta", "weather", "uwu", "bean",
    "advent", "reminder", "reminderview", "remindercancel",
})

# Exempt from the guard entirely: the owner-only, user-install /owodvent demo,
# which runs in servers the bot may not even be in.
GUARD_EXEMPT_APP_COMMANDS: frozenset[str] = frozenset({"owodvent"})

# custom_id prefixes of components/modals that still work outside protected
# guilds: the /owodvent demo gift button, and the /remindercancel picker.
EXTERNAL_ALLOWED_COMPONENT_PREFIXES: tuple[str, ...] = ("advent:demo:", "reminder:cancel:")

EXTERNAL_BLOCK_MESSAGE = "Sorry, this command is for Terrier Hub uses only!"
EXTERNAL_COMMAND_COOLDOWN_SECONDS = 5.0  # per user, per allowed command
EXTERNAL_BLOCK_NOTICE_COOLDOWN_SECONDS = 30.0  # per user, for prefix block replies


def is_restricted_guild(guild_id: int | None) -> bool:
    """True for a guild outside PROTECTED_GUILD_IDS. None (a DM, or no guild
    at all) is never restricted."""
    return guild_id is not None and guild_id not in PROTECTED_GUILD_IDS


def external_command_allowed(guild_id: int | None, root_name: str) -> bool:
    """Whether a command (by root name) may run in this guild."""
    if not is_restricted_guild(guild_id):
        return True
    return root_name in EXTERNAL_ALLOWED_COMMANDS or root_name in GUARD_EXEMPT_APP_COMMANDS


def external_component_allowed(guild_id: int | None, custom_id: str) -> bool:
    """Whether a component/modal interaction (by custom_id) may run here."""
    if not is_restricted_guild(guild_id):
        return True
    return custom_id.startswith(EXTERNAL_ALLOWED_COMPONENT_PREFIXES)


def external_mentions(guild_id: int | None, default: discord.AllowedMentions | None = None) -> discord.AllowedMentions | None:
    """AllowedMentions.none() outside protected guilds, else `default`
    (None = keep the bot-wide default, i.e. today's behavior)."""
    return discord.AllowedMentions.none() if is_restricted_guild(guild_id) else default


class LogColors:
    """Standard embed colors per log category. Keep these consistent across
    every cog that posts to a log channel."""
    JOIN = discord.Color.green()
    LEAVE = discord.Color.red()
    MEMBER = discord.Color.blue()
    SERVER = discord.Color.gold()
    MOD = discord.Color.dark_red()
    MESSAGE = discord.Color.dark_grey()
    MOD_DELETE = discord.Color.orange()
    EDIT = discord.Color.blurple()


def get_log_channel(bot: discord.Client, channel_id: int) -> discord.TextChannel | None:
    """Fetch a log channel by ID. Returns None (fail-silent) if the bot
    can't see it, so callers should always guard on this."""
    channel = bot.get_channel(channel_id)
    if isinstance(channel, discord.TextChannel):
        return channel
    return None


def format_duration(delta: timedelta) -> str:
    """Human-readable duration (e.g. "3 hours 15 minutes", "2 days"),
    granular enough to still be meaningful for spans under a day."""
    total_seconds = int(delta.total_seconds())
    if total_seconds <= 0:
        return "0 minutes"
    days, rem = divmod(total_seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, seconds = divmod(rem, 60)
    parts: list[str] = []
    if days:
        parts.append(f"{days} day{'s' if days != 1 else ''}")
    if hours:
        parts.append(f"{hours} hour{'s' if hours != 1 else ''}")
    if minutes:
        parts.append(f"{minutes} minute{'s' if minutes != 1 else ''}")
    if not parts and seconds:
        parts.append(f"{seconds} second{'s' if seconds != 1 else ''}")
    return " ".join(parts) if parts else "less than a minute"


def user_line(user: discord.abc.User) -> str:
    """Mention + plain username as literal text, so the name stays legible
    even after the account leaves the server or is deleted and the client
    can no longer resolve the mention."""
    return f"{user.mention} — **{user}** (`{user.id}`)"


async def resolve_user(bot: discord.Client, user_id: int) -> discord.User | None:
    """Cache lookup first, then an API fetch. Returns None if the account
    can't be resolved (deleted, or the fetch failed). Use before displaying
    a user known only by ID — a bare `<@id>` for a user the client hasn't
    cached renders as an unresolvable raw ID."""
    user = bot.get_user(user_id)
    if user is not None:
        return user
    try:
        return await bot.fetch_user(user_id)
    except discord.HTTPException:
        return None


async def user_line_by_id(bot: discord.Client, user_id: int) -> str:
    """user_line() for a user known only by ID, resolving them first. Falls
    back to just the ID if they can't be resolved."""
    user = await resolve_user(bot, user_id)
    return user_line(user) if user is not None else f"*Unknown user* (`{user_id}`)"


# ── Cross-cog deletion suppression ───────────────────────────────────────────
# Some cogs (e.g. scamImageCog) delete a message AND post their own richer
# log entry for it elsewhere (mod-log). Without this, MessageLogCog would
# also log the same deletion as a generic entry in #message-logs, duplicating
# it. Call suppress_message_log(message.id) immediately before you delete a
# message that's already being logged elsewhere.

_suppressed_message_ids: dict[int, float] = {}
_SUPPRESS_TTL_SECONDS = 30  # generous window to cover any delay before on_message_delete fires


def suppress_message_log(message_id: int) -> None:
    """Mark a message ID so MessageLogCog skips logging its deletion."""
    _suppressed_message_ids[message_id] = time.monotonic()


def is_suppressed(message_id: int) -> bool:
    """Check (and consume) a suppression flag for a message ID. Also
    opportunistically prunes stale entries so this dict can't grow unbounded."""
    now = time.monotonic()
    stale = [mid for mid, ts in _suppressed_message_ids.items() if now - ts > _SUPPRESS_TTL_SECONDS]
    for mid in stale:
        _suppressed_message_ids.pop(mid, None)

    ts = _suppressed_message_ids.pop(message_id, None)
    if ts is None:
        return False
    return (now - ts) <= _SUPPRESS_TTL_SECONDS


# ── Cross-cog mod-log suppression ────────────────────────────────────────────
# kickCog/timeoutCog/banCog each post their own (richer) embed to the mod-log
# channel right after performing an action, but that action — guild.kick(),
# member.timeout(), guild.ban()/unban() — also fires the matching gateway
# event that ModLogCog listens on, so without this it would post a second,
# duplicate, plainer entry for the same action. Call suppress_mod_log(...)
# right after the action call succeeds and before posting your own embed; the
# same pattern as suppress_message_log/is_suppressed above, just keyed on
# (user_id, action) instead of a message ID.

_suppressed_mod_log: dict[tuple[int, str], float] = {}
_MOD_LOG_SUPPRESS_TTL_SECONDS = 30  # generous window to cover audit-log propagation delay


def suppress_mod_log(user_id: int, action: str) -> None:
    """Mark a (user_id, action) pair so ModLogCog skips logging it. `action`
    is one of "kick", "timeout", "untimeout", "ban", "unban"."""
    _suppressed_mod_log[(user_id, action)] = time.monotonic()


def is_mod_log_suppressed(user_id: int, action: str) -> bool:
    """Check (and consume) a suppression flag for (user_id, action). Also
    opportunistically prunes stale entries so this dict can't grow unbounded."""
    now = time.monotonic()
    stale = [key for key, ts in _suppressed_mod_log.items() if now - ts > _MOD_LOG_SUPPRESS_TTL_SECONDS]
    for key in stale:
        _suppressed_mod_log.pop(key, None)

    ts = _suppressed_mod_log.pop((user_id, action), None)
    if ts is None:
        return False
    return (now - ts) <= _MOD_LOG_SUPPRESS_TTL_SECONDS


# ── Cross-cog role-change-log suppression ────────────────────────────────────
# lockinCog strips/restores a member's roles via two separate member.remove_
# roles()/add_roles() calls (one for the member's stashed roles, one for the
# lock-in role itself), each of which fires its own on_member_update gateway
# event — without this, ServerLogCog would post two separate, uncorrelated
# "roles updated" embeds for what's really one lock-in transition, instead of
# lockinCog's own single consolidated embed. Call suppress_role_log(user_id)
# right before each role-mutating call that's about to fire one of those
# events (once per call — each call consumes one suppression), same
# call-before-you-act pattern as suppress_mod_log above.

_suppressed_role_log: dict[int, list[float]] = {}
_ROLE_LOG_SUPPRESS_TTL_SECONDS = 30  # generous window to cover both sequential calls + gateway delay


def suppress_role_log(user_id: int) -> None:
    """Mark one upcoming on_member_update role-change event for `user_id` so
    ServerLogCog skips logging it. Call once per role-mutating call you're
    about to make (e.g. twice for a strip-then-add transition)."""
    _suppressed_role_log.setdefault(user_id, []).append(time.monotonic())


def is_role_log_suppressed(user_id: int) -> bool:
    """Check (and consume one) suppression flag for `user_id`. Also
    opportunistically prunes stale entries so this dict can't grow unbounded."""
    now = time.monotonic()
    for uid in list(_suppressed_role_log.keys()):
        _suppressed_role_log[uid] = [
            ts for ts in _suppressed_role_log[uid] if now - ts <= _ROLE_LOG_SUPPRESS_TTL_SECONDS
        ]
        if not _suppressed_role_log[uid]:
            del _suppressed_role_log[uid]

    timestamps = _suppressed_role_log.get(user_id)
    if not timestamps:
        return False
    timestamps.pop(0)
    if not timestamps:
        del _suppressed_role_log[user_id]
    return True


# ── Cross-cog purge attribution ──────────────────────────────────────────────
# PurgeCog's =purge bulk-deletes via TextChannel.purge(), which fires the same
# on_raw_bulk_message_delete event as any other bulk delete. Unlike
# suppress_message_log above, a purge should still show up in #message-logs —
# just attributed to the mod who ran it instead of logged as a generic,
# unattributed bulk delete. Call register_purge(...) right after the purge
# call succeeds, with the message IDs it actually deleted.

_purge_registry: dict[int, tuple[int, float]] = {}
_PURGE_TTL_SECONDS = 30  # generous window to cover any delay before on_raw_bulk_message_delete fires


def register_purge(message_ids: list[int], deleter_id: int, channel_id: int) -> None:
    """Record that `deleter_id` purged these message IDs from `channel_id`,
    so MessageLogCog can attribute the resulting bulk-delete log entry.
    `channel_id` isn't needed for the lookup (message IDs are already unique)
    but is accepted for a clearer call site."""
    _ = channel_id
    now = time.monotonic()
    for message_id in message_ids:
        _purge_registry[message_id] = (deleter_id, now)


def get_purger(message_id: int) -> int | None:
    """Check (and consume) purge attribution for a message ID — returns the
    deleter's user ID if it was part of a registered purge, else None. Also
    opportunistically prunes stale entries so this dict can't grow unbounded."""
    now = time.monotonic()
    stale = [mid for mid, (_, ts) in _purge_registry.items() if now - ts > _PURGE_TTL_SECONDS]
    for mid in stale:
        _purge_registry.pop(mid, None)

    entry = _purge_registry.pop(message_id, None)
    if entry is None:
        return None
    deleter_id, ts = entry
    if (now - ts) > _PURGE_TTL_SECONDS:
        return None
    return deleter_id


# ── Mod-queue stale-item reminder ────────────────────────────────────────────
# Any cog that posts an actionable item to LogChannels.QUEUE — something a mod
# must approve/deny/accept/reject (warn appeals, ban appeals, politics
# applications, and any future addition) — registers it here right after
# posting, and resolves it the moment a decision is made. Unlike the
# suppression registries above, this has to survive a restart (a mod could be
# sitting on a decision for most of the hour), so it's backed by a small JSON
# file rather than just an in-memory dict — same pattern as modvoteCog's
# modvotes.json. ModQueueReminderCog owns the periodic scan (see
# cogs/logging/modQueueReminderCog.py) and pings the mod role, once, for
# anything still unresolved an hour after it was registered.

_QUEUE_ITEMS_FILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "data", "mod_queue_reminders.json"
)
STALE_QUEUE_ITEM_SECONDS = 60 * 60  # 1 hour


def _load_queue_items() -> dict[str, dict]:
    if not os.path.exists(_QUEUE_ITEMS_FILE):
        return {}
    with open(_QUEUE_ITEMS_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def _save_queue_items(items: dict[str, dict]) -> None:
    os.makedirs(os.path.dirname(_QUEUE_ITEMS_FILE), exist_ok=True)
    with open(_QUEUE_ITEMS_FILE, "w", encoding="utf-8") as f:
        json.dump(items, f, indent=2)


def register_queue_item(*, message_id: int, channel_id: int) -> None:
    """Call right after successfully posting an actionable item to the mod
    queue, with the id of the message that was posted (the one carrying the
    decision buttons)."""
    items = _load_queue_items()
    items[str(message_id)] = {
        "channel_id": channel_id,
        "posted_ts": int(time.time()),
        "reminded": False,
    }
    _save_queue_items(items)


def resolve_queue_item(message_id: int) -> None:
    """Call the moment a decision is made (approve/deny/accept/reject, or the
    item becomes moot, e.g. its underlying warning was nullified) — stops the
    stale-item reminder from ever firing for this item."""
    items = _load_queue_items()
    if items.pop(str(message_id), None) is not None:
        _save_queue_items(items)


def get_stale_queue_items(now_ts: int) -> list[tuple[int, int]]:
    """Returns (message_id, channel_id) for every registered item posted more
    than an hour ago that hasn't been resolved or already reminded about —
    and marks them reminded, so this only ever fires once per item."""
    items = _load_queue_items()
    stale: list[tuple[int, int]] = []
    changed = False
    for key, entry in items.items():
        if entry.get("reminded"):
            continue
        if now_ts - entry["posted_ts"] >= STALE_QUEUE_ITEM_SECONDS:
            stale.append((int(key), entry["channel_id"]))
            entry["reminded"] = True
            changed = True
    if changed:
        _save_queue_items(items)
    return stale


# ── Cross-cog edit history ───────────────────────────────────────────────────
# ViewEditsCog records every content edit here (silently — nothing gets
# auto-posted to a log channel) so mods can look up a message's edit chain
# on demand via =viewedits/=viewedits, and so MessageLogCog can show the
# *whole* edit chain — not just the latest cached content — when a message
# that was edited gets deleted. In-memory only, same tradeoff as the
# suppression registries above: doesn't survive a restart, which is fine for
# a lookup/logging aid.

MAX_TRACKED_EDITED_MESSAGES = 2000  # oldest-tracked message evicted first past this
MAX_SNAPSHOTS_PER_MESSAGE = 12  # oldest revisions dropped first past this


@dataclass
class EditSnapshot:
    content: str
    at: datetime


@dataclass
class MessageEditRecord:
    channel_id: int
    author_id: int
    author_display: str
    snapshots: list[EditSnapshot] = field(default_factory=list)
    truncated: bool = False  # True once older revisions have been dropped for the cap above


_edit_history: OrderedDict[int, MessageEditRecord] = OrderedDict()


def record_edit(
    message_id: int,
    *,
    channel_id: int,
    author_id: int,
    author_display: str,
    before_content: str,
    new_content: str,
    created_at: datetime,
    edited_at: datetime,
) -> None:
    """Append one revision to a message's tracked edit chain, seeding the
    chain with `before_content` if this is the first edit seen for it.
    Call on every content edit (ViewEditsCog's on_raw_message_edit)."""
    record = _edit_history.get(message_id)
    if record is None:
        record = MessageEditRecord(
            channel_id=channel_id,
            author_id=author_id,
            author_display=author_display,
            snapshots=[EditSnapshot(content=before_content, at=created_at)],
        )
        _edit_history[message_id] = record
    else:
        _edit_history.move_to_end(message_id)

    record.snapshots.append(EditSnapshot(content=new_content, at=edited_at))
    if len(record.snapshots) > MAX_SNAPSHOTS_PER_MESSAGE:
        record.snapshots = record.snapshots[-MAX_SNAPSHOTS_PER_MESSAGE:]
        record.truncated = True

    while len(_edit_history) > MAX_TRACKED_EDITED_MESSAGES:
        _edit_history.popitem(last=False)


def get_edit_history(message_id: int) -> MessageEditRecord | None:
    """Peek at a message's tracked edit chain, if any. Non-destructive —
    unlike the suppression registries above, this isn't a one-shot flag, so
    both ViewEditsCog and MessageLogCog can read the same record."""
    return _edit_history.get(message_id)


def edit_history_fields(record: MessageEditRecord, *, max_len: int = 400) -> list[tuple[str, str]]:
    """Formats a MessageEditRecord's revisions as (name, value) pairs ready
    for embed.add_field(name=n, value=v, inline=False). Each revision's
    content is capped at max_len chars so a long chain stays comfortably
    under Discord's 6000-char combined embed limit."""
    total = len(record.snapshots)
    fields: list[tuple[str, str]] = []
    for i, snap in enumerate(record.snapshots, start=1):
        content = snap.content
        if len(content) > max_len:
            content = content[: max_len - 1].rstrip() + "…"
        label = f"Revision {i}/{total}"
        if i == total:
            label += " — current"
        elif i == 1 and not record.truncated:
            label += " — original"
        fields.append((f"{label} • <t:{int(snap.at.timestamp())}:f>", content))
    return fields
