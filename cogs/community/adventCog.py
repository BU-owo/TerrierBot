from __future__ import annotations

import asyncio
import io
import logging
import os
import random
import re
import shelve
import time
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import discord
from discord import app_commands
from discord.ext import commands, tasks

from bot import TerrierBot, Context, ERROR_CHANNEL_ID
from ..logging.logConfig import MOD_ROLE_ID

EASTERN = ZoneInfo("America/New_York")

# The December this calendar runs for. Before Dec 1 nothing is open, after
# Dec 31 every day is. Bump this (and clear the cache dir) for next year.
ADVENT_YEAR = 2026

POST_CHANNEL_ID = 1396542256445391069
# /adventpost test gifts (and their reveals) always go here, never the real channel.
TEST_CHANNEL_ID = 1431031698510053427
# Reserved test day: upload with caption "0 test". Only /adventpost accepts it;
# it's never scheduled, never in /advent autocomplete, and /advent 0 is refused.
TEST_DAY = 0
# Mods drop one image per message here, captioned "<day> <name>", e.g.
# "1 cowondy cane". Looked up at use time, never stored in the repo.
UPLOAD_CHANNEL_ID = 1576645411685404732
UPLOAD_SCAN_LIMIT = 1000
CAPTION_RE = re.compile(r"(\d{1,2})\s+(.+)")
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".webp")
# Only day -> (message id, name) is cached, never bytes or CDN URLs.
INDEX_TTL_SECONDS = 60

# Disk copy of each image after its first download, so the gift still works
# if the upload message gets deleted. Outside the repo and the PM2 watch dir.
CACHE_DIR = os.path.join(os.path.expanduser("~"), "terrierbot_data", "advent")

# Daily schedule, all ET.
WINDOW_START_HOUR = 9
WINDOW_END_HOUR = 19
FALLBACK_HOUR, FALLBACK_MINUTE = 18, 30
ACTIVE_MESSAGE_COUNT = 5
ACTIVE_WINDOW = timedelta(minutes=10)
REPOST_AFTER_SECONDS = 20 * 60
MAX_POSTS = 4  # first post + 3 reposts
MISSING_RECHECK_SECONDS = 10 * 60

SHELVE_FILE = "terrierbot.shelve"
# Per-day state lives at advent_day_<year>_<dd> (see _day_key).
# {str(day): {"name": str, "file": str, "source_id": int}} for the disk cache.
CACHE_META_KEY = "advent_cache"
# {str(message_id): user_id} for /adventpost test gifts. Kept apart from the
# real per-day state so a test can never block or mark a real day.
TEST_OPENED_KEY = "advent_test_opened"
# {str(message_id): user_id} for /owodvent demo gifts. Never touches the real
# per-day state or TEST_OPENED_KEY.
DEMO_OPENED_KEY = "advent_demo_opened"
# Only this user can run the user-installed /owodvent demo command.
DEMO_USER_ID = 1274047585098793034
# How long /owodvent waits on the image index before deferring.
DEMO_QUICK_CHECK_SECONDS = 2.0

# ── Gift look (tweak freely) ─────────────────────────────────────────────────
# Mostly delicate unicode glyphs, with a few emoji as accents.
BORDER = "₊˚｡⋆❆⋆｡˚₊ ₊˚｡⋆❆⋆｡˚₊ ₊˚｡⋆❆⋆｡˚₊"
GIFT_TITLE = "❄️ owodvent calendar ❄️"
DAY_LINE = "✧ Day {day}! ✧"
BODY_LINE = "🎁 Collect a new owo every day of the month! ✨"
OPENED_LINE = "🎁 Opened by **{user}**"
TEST_FOOTER = "✧ test gift, doesn't count"
# Small caption under the revealed picture.
REVEAL_FOOTER = "✧ see past days with /advent [day] ✧"
# Left-bar color for every advent embed: icy blue.
EMBED_COLOR = discord.Color(0x9BD3F2)


def _is_mod_member(user: discord.abc.User) -> bool:
    return isinstance(user, discord.Member) and any(r.id == MOD_ROLE_ID for r in user.roles)


def _day_key(day: int) -> str:
    return f"advent_day_{ADVENT_YEAR}_{day:02d}"


def _load_day(day: int) -> dict[str, Any]:
    with shelve.open(SHELVE_FILE) as sh:
        return dict(sh.get(_day_key(day), {}))


def _save_day(day: int, state: dict[str, Any]) -> None:
    with shelve.open(SHELVE_FILE) as sh:
        sh[_day_key(day)] = state


def _now() -> datetime:
    return datetime.now(EASTERN)


def _is_advent_month(now: datetime) -> bool:
    return now.year == ADVENT_YEAR and now.month == 12


def _is_after_advent(now: datetime) -> bool:
    return (now.year, now.month) > (ADVENT_YEAR, 12)


def _at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(ADVENT_YEAR, 12, day, hour, minute, tzinfo=EASTERN)


def _gift_embed(day: int, *, opened_by: str | None = None, test: bool = False) -> discord.Embed:
    lines = [
        BORDER,
        f"# {GIFT_TITLE}",
        f"**{DAY_LINE.format(day=day)}**",
        BODY_LINE,
    ]
    if opened_by is not None:
        lines += ["", OPENED_LINE.format(user=discord.utils.escape_markdown(opened_by))]
    lines += ["", BORDER]
    embed = discord.Embed(description="\n".join(lines), color=EMBED_COLOR)
    if test:
        embed.set_footer(text=TEST_FOOTER)
    return embed


class AdventGiftButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"advent:(?P<kind>open|test):(?P<day>\d{1,2})",
):
    """Persistent "Click to Open Gift" button. The day is in the custom_id, so
    old gifts keep working after a restart."""

    def __init__(self, day: int, *, test: bool = False):
        self.day = day
        self.test = test
        super().__init__(
            discord.ui.Button(
                label="Click to Open Gift",
                emoji="🎁",
                style=discord.ButtonStyle.primary,
                custom_id=f"advent:{'test' if test else 'open'}:{day}",
            )
        )

    @classmethod
    async def from_custom_id(
        cls, interaction: discord.Interaction, item: discord.ui.Button, match: re.Match[str], /
    ) -> AdventGiftButton:
        return cls(int(match["day"]), test=match["kind"] == "test")

    async def callback(self, interaction: discord.Interaction) -> None:
        cog = interaction.client.get_cog("Advent")
        if not isinstance(cog, AdventCog):
            await interaction.response.send_message("the gift is stuck rn, try again in a sec", ephemeral=True)
            return
        await cog.handle_open(interaction, self.day, test=self.test)


def _gift_view(day: int, *, test: bool = False) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    view.add_item(AdventGiftButton(day, test=test))
    return view


class AdventDemoGiftButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"advent:demo:(?P<day>\d{1,2})",
):
    """Persistent button for /owodvent demo gifts. Works where the bot isn't a
    member, so everything goes through the interaction."""

    def __init__(self, day: int):
        self.day = day
        super().__init__(
            discord.ui.Button(
                label="Click to Open Gift",
                emoji="🎁",
                style=discord.ButtonStyle.primary,
                custom_id=f"advent:demo:{day}",
            )
        )

    @classmethod
    async def from_custom_id(
        cls, interaction: discord.Interaction, item: discord.ui.Button, match: re.Match[str], /
    ) -> AdventDemoGiftButton:
        return cls(int(match["day"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        cog = interaction.client.get_cog("Advent")
        if not isinstance(cog, AdventCog):
            await interaction.response.send_message("the gift is stuck rn, try again in a sec", ephemeral=True)
            return
        await cog.handle_demo_open(interaction, self.day)


def _demo_view(day: int) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    view.add_item(AdventDemoGiftButton(day))
    return view


async def setup(bot: TerrierBot):
    bot.add_dynamic_items(AdventGiftButton, AdventDemoGiftButton)
    await bot.add_cog(AdventCog(bot))


async def teardown(bot: TerrierBot):
    bot.remove_dynamic_items(AdventGiftButton, AdventDemoGiftButton)


class AdventCog(commands.Cog, name="Advent", description="The December owodvent calendar."):
    def __init__(self, bot: TerrierBot):
        self.bot = bot
        self._locks: dict[str, asyncio.Lock] = {}
        self._index: dict[int, tuple[int, str]] = {}
        self._index_at = 0.0
        self._index_lock = asyncio.Lock()
        self._missing_checked_at: dict[int, float] = {}
        self._perms_checked = False

    async def cog_load(self) -> None:
        self.scheduler.start()

    async def cog_unload(self) -> None:
        self.scheduler.cancel()

    def _lock(self, key: str) -> asyncio.Lock:
        return self._locks.setdefault(key, asyncio.Lock())

    # ── channels / alerts ────────────────────────────────────────────────────

    async def _channel(self, channel_id: int) -> discord.TextChannel | None:
        channel = self.bot.get_channel(channel_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(channel_id)
            except discord.HTTPException:
                return None
        return channel if isinstance(channel, discord.TextChannel) else None

    async def _alert(self, text: str) -> None:
        logging.warning("adventCog: %s", text)
        channel = await self._channel(ERROR_CHANNEL_ID)
        if channel is None:
            return
        try:
            await channel.send(f"🎄 **advent:** {text}", allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            logging.exception("adventCog: couldn't send alert")

    async def _check_permissions(self) -> None:
        """Runs once per startup; alerts the error channel if the bot is missing
        anything the calendar needs."""
        problems: list[str] = []
        if not self.bot.intents.message_content:
            problems.append("message_content intent is off, so upload captions can't be read")

        upload = await self._channel(UPLOAD_CHANNEL_ID)
        post = await self._channel(POST_CHANNEL_ID)
        if upload is None:
            problems.append(f"can't see the upload channel <#{UPLOAD_CHANNEL_ID}>")
        else:
            perms = upload.permissions_for(upload.guild.me)
            for name in ("view_channel", "read_message_history"):
                if not getattr(perms, name):
                    problems.append(f"missing `{name}` in <#{UPLOAD_CHANNEL_ID}>")
        for channel_id, label in ((POST_CHANNEL_ID, "post"), (TEST_CHANNEL_ID, "test")):
            channel = post if channel_id == POST_CHANNEL_ID else await self._channel(channel_id)
            if channel is None:
                problems.append(f"can't see the {label} channel <#{channel_id}>")
                continue
            perms = channel.permissions_for(channel.guild.me)
            for name in ("view_channel", "send_messages", "embed_links", "attach_files", "read_message_history"):
                if not getattr(perms, name):
                    problems.append(f"missing `{name}` in <#{channel_id}>")

        if problems:
            await self._alert("permission problems:\n- " + "\n- ".join(problems))

    # ── image lookup ─────────────────────────────────────────────────────────

    @staticmethod
    def _image_attachment(message: discord.Message) -> discord.Attachment | None:
        for att in message.attachments:
            if (att.content_type or "").startswith("image/") or att.filename.lower().endswith(IMAGE_EXTS):
                return att
        return None

    async def _upload_index(self, *, force: bool = False) -> dict[int, tuple[int, str]]:
        """day -> (upload message id, name), newest upload per day winning."""
        async with self._index_lock:
            if not force and time.monotonic() - self._index_at < INDEX_TTL_SECONDS:
                return self._index
            channel = await self._channel(UPLOAD_CHANNEL_ID)
            if channel is None:
                return self._index
            index: dict[int, tuple[int, str]] = {}
            try:
                async for message in channel.history(limit=UPLOAD_SCAN_LIMIT):  # newest first
                    match = CAPTION_RE.fullmatch(message.content.strip())
                    if match is None or self._image_attachment(message) is None:
                        continue
                    day = int(match.group(1))
                    if TEST_DAY <= day <= 31 and day not in index:
                        index[day] = (message.id, match.group(2).strip())
            except discord.HTTPException:
                logging.exception("adventCog: couldn't scan the upload channel")
                return self._index
            self._index = index
            self._index_at = time.monotonic()
            return index

    @staticmethod
    def _cache_meta() -> dict[str, dict[str, Any]]:
        with shelve.open(SHELVE_FILE) as sh:
            return dict(sh.get(CACHE_META_KEY, {}))

    def _cached_entry(self, day: int) -> dict[str, Any] | None:
        entry = self._cache_meta().get(str(day))
        if entry is None or not os.path.exists(entry["file"]):
            return None
        return entry

    async def _available_days(self, *, force: bool = False) -> set[int]:
        index = await self._upload_index(force=force)
        days = set(index)
        days.update(d for d in range(TEST_DAY, 32) if self._cached_entry(d) is not None)
        return days

    async def _has_image(self, day: int) -> bool:
        return day in await self._available_days(force=True)

    @staticmethod
    def _write_cache_blocking(path: str, data: bytes) -> None:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, path)

    @staticmethod
    def _read_blocking(path: str) -> bytes:
        with open(path, "rb") as f:
            return f.read()

    async def _get_image(self, day: int) -> tuple[str, discord.File] | None:
        """(name, file) for a day. Fetches the upload message fresh so the CDN
        URL is never stale, caches to disk, and falls back to the disk copy if
        the upload is gone. Only ever one image's bytes in memory."""
        index = await self._upload_index(force=True)
        found = index.get(day)
        channel = await self._channel(UPLOAD_CHANNEL_ID) if found is not None else None
        if found is not None and channel is not None:
            message_id, name = found
            try:
                message = await channel.fetch_message(message_id)
                att = self._image_attachment(message)
                if att is not None:
                    data = await att.read()
                    ext = os.path.splitext(att.filename)[1].lower() or ".png"
                    filename = f"advent_day_{day:02d}{ext}"
                    entry = self._cache_meta().get(str(day))
                    if entry is None or entry.get("source_id") != message.id or not os.path.exists(entry["file"]):
                        path = os.path.join(CACHE_DIR, filename)
                        try:
                            await asyncio.to_thread(self._write_cache_blocking, path, data)
                            with shelve.open(SHELVE_FILE) as sh:
                                meta = dict(sh.get(CACHE_META_KEY, {}))
                                meta[str(day)] = {"name": name, "file": path, "source_id": message.id}
                                sh[CACHE_META_KEY] = meta
                        except OSError:
                            logging.exception("adventCog: couldn't write cache for day %d", day)
                    return name, discord.File(io.BytesIO(data), filename=filename)
            except discord.NotFound:
                pass  # upload deleted; fall back to the disk copy
            except discord.HTTPException:
                logging.exception("adventCog: couldn't fetch upload for day %d", day)

        entry = self._cached_entry(day)
        if entry is None:
            return None
        try:
            data = await asyncio.to_thread(self._read_blocking, entry["file"])
        except OSError:
            return None
        return entry["name"], discord.File(io.BytesIO(data), filename=os.path.basename(entry["file"]))

    async def _send_reveal(self, destination: discord.abc.Messageable, day: int) -> bool:
        result = await self._get_image(day)
        if result is None:
            return False
        name, file = result
        # Same decor as the gift. Embed images always sit below the description,
        # so the bottom rows go in the footer to frame the picture.
        embed = discord.Embed(
            description="\n".join([
                BORDER,
                f"**{GIFT_TITLE}**",
                f"# ✧ Day {day}: {discord.utils.escape_markdown(name)} ✧",
            ]),
            color=EMBED_COLOR,
        )
        embed.set_image(url=f"attachment://{file.filename}")
        embed.set_footer(text=REVEAL_FOOTER)
        await destination.send(embed=embed, file=file, allowed_mentions=discord.AllowedMentions.none())
        return True

    # ── posting ──────────────────────────────────────────────────────────────

    async def _channel_is_active(self, channel: discord.TextChannel) -> bool:
        cutoff = discord.utils.utcnow() - ACTIVE_WINDOW
        count = 0
        async for message in channel.history(limit=200, after=cutoff):
            if not message.author.bot:
                count += 1
                if count >= ACTIVE_MESSAGE_COUNT:
                    return True
        return False

    async def _find_existing_post(self, channel: discord.TextChannel, day: int) -> discord.Message | None:
        """Recovers a gift we sent but never recorded (crash right after send),
        so a restart can't double-post."""
        custom_id = f"advent:open:{day}"
        after = _at(day, 0)
        async for message in channel.history(limit=200, after=after):
            if message.author.id != self.bot.user.id:  # type: ignore[union-attr]
                continue
            for row in message.components:
                for child in getattr(row, "children", []):
                    if getattr(child, "custom_id", None) == custom_id:
                        return message
        return None

    async def _send_gift(self, channel: discord.TextChannel, day: int, *, test: bool = False) -> discord.Message:
        return await channel.send(
            embed=_gift_embed(day, test=test),
            view=_gift_view(day, test=test),
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @tasks.loop(minutes=1)
    async def scheduler(self) -> None:
        try:
            await self._tick()
        except Exception as exc:
            logging.exception("adventCog: scheduler tick failed")
            await self.bot.report_exception(category="task", affected="adventCog.scheduler", error=exc)

    @scheduler.before_loop
    async def _before_scheduler(self) -> None:
        await self.bot.wait_until_ready()

    async def _tick(self) -> None:
        if not self._perms_checked:
            self._perms_checked = True
            await self._check_permissions()

        now = _now()
        if not _is_advent_month(now):
            return
        day = now.day
        key = _day_key(day)

        async with self._lock(key):
            state = _load_day(day)

            # Today's plan: picked on the first tick after midnight, or from
            # whatever's left of the window if we started up mid-day. A saved
            # unposted time past the window's end (e.g. from an older, later
            # window) is re-picked too.
            if "scheduled_ts" not in state or (
                state.get("post_count", 0) == 0
                and state["scheduled_ts"] > max(_at(day, WINDOW_END_HOUR), now).timestamp()
            ):
                start = max(_at(day, WINDOW_START_HOUR), now)
                end = _at(day, WINDOW_END_HOUR)
                ts = random.uniform(start.timestamp(), end.timestamp()) if start < end else now.timestamp()
                state["scheduled_ts"] = ts
                state.setdefault("post_count", 0)
                _save_day(day, state)
                logging.info(
                    "adventCog: day %d scheduled for %s",
                    day, datetime.fromtimestamp(ts, EASTERN).strftime("%H:%M %Z"),
                )

            if state.get("opened_by") is not None:
                return

            channel = await self._channel(POST_CHANNEL_ID)
            if channel is None:
                return
            post_count = state.get("post_count", 0)

            if post_count == 0:
                await self._maybe_first_post(channel, day, state, now)
            elif post_count < MAX_POSTS and time.time() - state.get("last_post_ts", 0) >= REPOST_AFTER_SECONDS:
                await self._repost(channel, day, state)

    async def _maybe_first_post(
        self, channel: discord.TextChannel, day: int, state: dict[str, Any], now: datetime
    ) -> None:
        if now.timestamp() < state["scheduled_ts"]:
            return

        last_check = self._missing_checked_at.get(day)
        if last_check is not None and time.monotonic() - last_check < MISSING_RECHECK_SECONDS:
            return
        if not await self._has_image(day):
            self._missing_checked_at[day] = time.monotonic()
            if not state.get("missing_alerted"):
                state["missing_alerted"] = True
                _save_day(day, state)
                await self._alert(
                    f"no picture for **day {day}** in <#{UPLOAD_CHANNEL_ID}> (caption should be like "
                    f"`{day} cowondy cane`), so I'm not posting today's gift. I'll keep checking."
                )
            return
        self._missing_checked_at.pop(day, None)

        fallback = now >= _at(day, FALLBACK_HOUR, FALLBACK_MINUTE)
        if not fallback and not await self._channel_is_active(channel):
            return

        existing = await self._find_existing_post(channel, day)
        message = existing or await self._send_gift(channel, day)
        state.update(message_id=message.id, post_count=1, last_post_ts=message.created_at.timestamp())
        _save_day(day, state)
        logging.info("adventCog: posted day %d (%s)", day, "fallback" if fallback else "active chat")

    async def _repost(self, channel: discord.TextChannel, day: int, state: dict[str, Any]) -> None:
        old_id = state.get("message_id")
        if old_id is not None:
            try:
                await channel.get_partial_message(old_id).delete()
            except discord.NotFound:
                pass
            except discord.HTTPException:
                logging.exception("adventCog: couldn't delete old gift for day %d", day)
        message = await self._send_gift(channel, day)
        state.update(
            message_id=message.id,
            post_count=state.get("post_count", 0) + 1,
            last_post_ts=time.time(),
        )
        _save_day(day, state)
        logging.info("adventCog: reposted day %d (post %d/%d)", day, state["post_count"], MAX_POSTS)

    # ── opening ──────────────────────────────────────────────────────────────

    async def handle_open(self, interaction: discord.Interaction, day: int, *, test: bool) -> None:
        await interaction.response.defer()
        message = interaction.message
        channel = interaction.channel
        if message is None or channel is None:
            return

        lock_key = f"advent_test_{message.id}" if test else _day_key(day)
        async with self._lock(lock_key):
            if test:
                with shelve.open(SHELVE_FILE) as sh:
                    opened = dict(sh.get(TEST_OPENED_KEY, {}))
                    already = str(message.id) in opened
                    if not already:
                        opened[str(message.id)] = interaction.user.id
                        sh[TEST_OPENED_KEY] = opened
            else:
                state = _load_day(day)
                already = state.get("opened_by") is not None
                if not already:
                    state["opened_by"] = interaction.user.id
                    state["opened_ts"] = time.time()
                    _save_day(day, state)

        if already:
            await interaction.followup.send("someone already opened this one!", ephemeral=True)
            return

        try:
            await interaction.edit_original_response(
                embed=_gift_embed(day, opened_by=interaction.user.display_name, test=test), view=None
            )
        except discord.HTTPException:
            logging.exception("adventCog: couldn't edit opened gift for day %d", day)

        try:
            if not await self._send_reveal(channel, day):  # type: ignore[arg-type]
                await channel.send(  # type: ignore[union-attr]
                    f"uh oh, the elves lost the picture for day {day} 😭 mods have been told",
                    allowed_mentions=discord.AllowedMentions.none(),
                )
                await self._alert(f"day {day} was opened but I couldn't find its picture anywhere")
        except discord.HTTPException as exc:
            await self.bot.report_exception(category="advent", affected=f"reveal:day{day}", error=exc)

    # ── /advent ──────────────────────────────────────────────────────────────

    @staticmethod
    def _today_opened(now: datetime) -> bool:
        return _is_advent_month(now) and _load_day(now.day).get("opened_by") is not None

    def _refusal(self, day: int | None, now: datetime) -> str | None:
        """None if the day can be shown, else a casual reason why not."""
        if day == TEST_DAY:
            return "day 0 isn't a real day silly, the calendar starts at day 1"
        if _is_after_advent(now):
            if day is None:
                return "the calendar's all done! pick a day, like `/advent day:1`"
            return None if 1 <= day <= 31 else "december only has 31 days silly"
        if not _is_advent_month(now):
            return "no peeking! the owodvent calendar starts december 1st 🎄"
        if day is None or day == now.day:
            return None if self._today_opened(now) else "today's gift hasn't been opened yet 👀"
        if not 1 <= day <= 31:
            return "december only has 31 days silly"
        if day > now.day:
            return f"no peeking! day {day} isn't here yet ❄️"
        return None

    async def _day_autocomplete(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[int]]:
        now = _now()
        days = await self._available_days()
        eligible = [d for d in sorted(days) if self._refusal(d, now) is None]
        index = self._index
        cache = self._cache_meta()
        choices = []
        for d in eligible:
            name = index[d][1] if d in index else cache.get(str(d), {}).get("name", "")
            label = f"Day {d}: {name}" if name else f"Day {d}"
            if current and current.lower() not in label.lower():
                continue
            choices.append(app_commands.Choice(name=label[:100], value=d))
        return choices[:25]

    @commands.hybrid_command(
        name="advent",
        description="See an owodvent calendar gift (today's once it's opened, or a past day).",
    )
    @app_commands.describe(day="Which day of December (leave blank for today)")
    @app_commands.autocomplete(day=_day_autocomplete)
    async def advent(self, ctx: Context, day: int | None = None) -> None:
        now = _now()
        refusal = self._refusal(day, now)
        if refusal is not None:
            await ctx.send(refusal, ephemeral=True)
            return
        if day is None:
            day = now.day

        await ctx.defer()
        if not await self._send_reveal(ctx, day):
            await ctx.send(f"hmm i can't find the picture for day {day} rn 😔 the elves must've misplaced it")

    @commands.hybrid_command(name="adventpost", description="Post a test gift for any day right now (mod role required).")
    @app_commands.describe(day="Which day's gift to post")
    @commands.check(lambda ctx: _is_mod_member(ctx.author))
    async def advent_post(self, ctx: Context, day: int) -> None:
        await ctx.defer(ephemeral=True)
        if not TEST_DAY <= day <= 31:
            await ctx.send("day has to be 0-31 (0 is the test day)", ephemeral=True)
            return
        if not await self._has_image(day):
            await ctx.send(f"there's no picture for day {day} in <#{UPLOAD_CHANNEL_ID}> yet, so nothing to post", ephemeral=True)
            return
        channel = await self._channel(TEST_CHANNEL_ID)
        if channel is None:
            await ctx.send("i can't see the test channel 😭", ephemeral=True)
            return
        message = await self._send_gift(channel, day, test=True)
        await ctx.send(f"test gift for day {day} is up: {message.jump_url}", ephemeral=True)

    # ── /owodvent (user-installed demo) ─────────────────────────────────────
    # The bot may not be in the server this runs in, so this only ever uses the
    # interaction (response / followup / edit). No channel or guild lookups.

    async def _demo_autocomplete(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[int]]:
        if interaction.user.id != DEMO_USER_ID:
            return []
        days = sorted(d for d in await self._available_days() if 1 <= d <= 31)
        index = self._index
        cache = self._cache_meta()
        choices = []
        for d in days:
            name = index[d][1] if d in index else cache.get(str(d), {}).get("name", "")
            label = f"Day {d}: {name}" if name else f"Day {d}"
            if current and current.lower() not in label.lower():
                continue
            choices.append(app_commands.Choice(name=label[:100], value=d))
        return choices[:25]

    @app_commands.command(name="owodvent", description="Post an owodvent gift here (demo).")
    @app_commands.allowed_installs(guilds=False, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @app_commands.describe(day="Which day's gift (leave blank for today)")
    @app_commands.autocomplete(day=_demo_autocomplete)
    async def owodvent(self, interaction: discord.Interaction, day: app_commands.Range[int, 1, 31] | None = None) -> None:
        if interaction.user.id != DEMO_USER_ID:
            await interaction.response.send_message("this one's not for you, sorry! 🎄", ephemeral=True)
            return
        if day is None:
            now = _now()
            day = now.day if now.month == 12 else 1

        missing = f"no picture for day {day} yet, so no gift 😔 the elves are still wrapping it"
        # The index is usually warm (autocomplete fills it), so try to answer
        # with the gift as the command's own reply. If the scan is slow, defer
        # ephemerally and post the gift as a public followup instead.
        lookup = asyncio.ensure_future(self._available_days())
        try:
            days = await asyncio.wait_for(asyncio.shield(lookup), timeout=DEMO_QUICK_CHECK_SECONDS)
        except asyncio.TimeoutError:
            await interaction.response.defer(ephemeral=True, thinking=True)
            days = await lookup
            if day not in days:
                await interaction.edit_original_response(content=missing)
                return
            await interaction.edit_original_response(content=f"day {day} gift is up ✨")
            await interaction.followup.send(
                embed=_gift_embed(day), view=_demo_view(day), allowed_mentions=discord.AllowedMentions.none()
            )
            return

        if day not in days:
            await interaction.response.send_message(missing, ephemeral=True)
            return
        await interaction.response.send_message(
            embed=_gift_embed(day), view=_demo_view(day), allowed_mentions=discord.AllowedMentions.none()
        )

    async def handle_demo_open(self, interaction: discord.Interaction, day: int) -> None:
        await interaction.response.defer()
        message = interaction.message
        if message is None:
            return

        async with self._lock(f"advent_demo_{message.id}"):
            with shelve.open(SHELVE_FILE) as sh:
                opened = dict(sh.get(DEMO_OPENED_KEY, {}))
                already = str(message.id) in opened
                if not already:
                    opened[str(message.id)] = interaction.user.id
                    sh[DEMO_OPENED_KEY] = opened

        if already:
            await interaction.followup.send("someone already opened this one!", ephemeral=True)
            return

        try:
            await interaction.edit_original_response(
                embed=_gift_embed(day, opened_by=interaction.user.display_name),
                view=None,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.HTTPException:
            logging.exception("adventCog: couldn't edit opened demo gift for day %d", day)

        try:
            result = await self._get_image(day)
            if result is None:
                await interaction.followup.send(
                    f"uh oh, the elves lost the picture for day {day} 😭",
                    allowed_mentions=discord.AllowedMentions.none(),
                )
                return
            name, file = result
            await interaction.followup.send(
                f"Day {day}: {discord.utils.escape_markdown(name)}",
                file=file,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.HTTPException as exc:
            await self.bot.report_exception(category="advent", affected=f"demo_reveal:day{day}", error=exc)
