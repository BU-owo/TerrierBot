import difflib
from dataclasses import dataclass

import discord
from discord import app_commands
from discord.ext import commands
from bot import TerrierBot, Context


async def setup(bot: TerrierBot):
    await bot.add_cog(HelpCog(bot))


# ── Topic pages (=help <topic>) ──────────────────────────────────────────────
# One embed per topic, so none of this counts against the main list's
# 1,024-characters-per-field limit. `aliases` are extra names that open the page
# (every command in the topic, plus a couple of plurals).


@dataclass(frozen=True)
class HelpTopic:
    slug: str
    title: str
    description: str
    fields: tuple[tuple[str, str], ...]
    aliases: tuple[str, ...] = ()


TOPICS: tuple[HelpTopic, ...] = (
    HelpTopic(
        slug="squadping",
        title="📣 Squad Ping",
        description="Pingable groups anyone can make, no roles needed. Join a squad, then ping everyone in it.",
        fields=(
            (
                "Commands",
                "`=squadpinglist` / `/squadpinglist` `[name]` — see every squad, or who's in one\n"
                "`=squadpingmanage` / `/squadpingmanage` `add|remove <name>` — join or leave a squad\n"
                "`=squadping` / `/squadping` `<name>` — ping the squad\n"
                "`=squadpingcreate` / `/squadpingcreate` `<name> <description>` — make a new squad",
            ),
            (
                "Example",
                "`=squadpingcreate boardgames weekly game night` — make a squad\n"
                "`=squadpingmanage add boardgames` — join it\n"
                "`=squadpinglist boardgames` — see who's in it\n"
                "`=squadping boardgames` — ping everyone in it",
            ),
        ),
        aliases=("squadpinglist", "squadpingmanage", "squadpingcreate", "squad", "squads"),
    ),
    HelpTopic(
        slug="dining",
        title="🍽️ Dining",
        description="Menus, hours and what's open right now at BU Dining.",
        fields=(
            (
                "Commands",
                "`=dining` / `/dining` `<hall> [meal] [day] [diet]` — a hall's menu\n"
                "`=dininghours` / `/dininghours` `<hall>` — a hall's hours for the week\n"
                "`=diningopen` / `/diningopen` `[area]` — which dining spots are open right now",
            ),
            (
                "Options",
                "**hall:** `marciano`, `warren`, `west`, `fenway`. Fenway's menu is on Sodexo's site, "
                "so `/dining fenway` just gives you a link.\n"
                "**meal:** `breakfast`, `brunch`, `lunch`, `dinner`. Default is the current or next meal.\n"
                "**day:** `today` or `tomorrow`. Default is today.\n"
                "**diet:** `vegan`, `vegetarian`, `gluten-free`, `halal`. Shortcuts: `vg`, `veg`, `gf`.\n"
                "**area** (for `/diningopen`): `Central`, `East`, `West`, `Fenway`.",
            ),
            (
                "Examples",
                "`=dining warren dinner tomorrow vegan` — Warren's vegan dinner menu for tomorrow\n"
                "`=dininghours marciano` — Marciano's hours for the week\n"
                "`=diningopen East` — what's open on East campus right now",
            ),
        ),
        aliases=("dininghours", "diningopen", "dining hall", "dining halls"),
    ),
    HelpTopic(
        slug="quote",
        title="💬 Quote book",
        description="Turn a message into a quote image, then save the good ones to the server's book.",
        fields=(
            (
                "Making a quote",
                "`=quote` / `/quote` `[link or ID]` — quote a message. Or reply to a message with `=quote`.\n"
                "Pick a look with the style buttons: Classic, Sunset, Last words, Greentext.\n"
                "Hit 📖 **Add to Quote Book** to save it. It goes in with the style that's showing.",
            ),
            (
                "Browsing the book",
                "`=quotebook` / `/quotebook` — flip through the book, newest first. Only you see it.\n"
                "`=quotebook random` / `/quotebook random` — post a random quote\n"
                "`=quotebook 12` / `/quotebook 12` — post entry #12\n"
                "`=quotebook @someone` / `/quotebook @someone` — post a random quote by them",
            ),
            (
                "Removing a quote",
                "Use the 🗑️ **Delete** button on an entry. The person quoted, whoever added it, or a mod can do it.",
            ),
        ),
        aliases=("quotebook", "quotes"),
    ),
    HelpTopic(
        slug="reminder",
        title="⏰ Reminders",
        description="I'll ping you in the channel and DM you when it's time.",
        fields=(
            (
                "Commands",
                "`=reminder` / `/reminder` `<when> <message>` — set one\n"
                "`=reminderview` / `/reminderview` — see your upcoming reminders\n"
                "`=remindercancel` / `/remindercancel` — pick one to cancel",
            ),
            (
                "Saying when (all times are Eastern)",
                "**In a while:** `30m`, `2h`, `1d 3h`, `in 2 hours 15 minutes`, `1 week`\n"
                "**At a time:** `3pm`, `tomorrow 9:30am`, `10/15 6pm`, `oct 15 6pm`, `2026-10-15 18:00`\n"
                "With `=reminder`, quote the time if it has spaces: `=reminder \"tomorrow 9am\" submit the form`",
            ),
        ),
        aliases=("reminders", "reminderview", "remindercancel"),
    ),
)

# Every name that opens a page -> that page's slug.
TOPIC_LOOKUP: dict[str, str] = {}
for _topic in TOPICS:
    TOPIC_LOOKUP[_topic.slug] = _topic.slug
    for _alias in _topic.aliases:
        TOPIC_LOOKUP[_alias] = _topic.slug
TOPICS_BY_SLUG: dict[str, HelpTopic] = {t.slug: t for t in TOPICS}
TOPIC_LIST = ", ".join(f"`{t.slug}`" for t in TOPICS)

FOOTER_TEXT = "⋆⁺₊✧ ✧₊⁺⋆ — woof! — ⋆⁺₊✧ ✧₊⁺⋆"

# ── Main list (=help) ────────────────────────────────────────────────────────
# One embed per category, all in the same message, each with its own color so
# the groups are easy to tell apart. (Discord allows 10 embeds per message and
# 6,000 characters across them.) The title and intro sit in the message text.

MAIN_HEADER = (
    "# 🐾 TerrierBot Commands 🐾\n"
    "Use the `=` prefix or `/` slash commands where available!\n"
    "Want details? Tap a button below, or try `=help squadping`, `dining`, `quote` or `reminder`."
)

# (title, color, text, footer). A footer of None means no footer. The pointer
# footers ("=help dining …") sit under the groups that have a detail page; the
# woof footer closes the message on the last embed.
MAIN_SECTIONS: tuple[tuple[str, discord.Color, str, str | None], ...] = (
    (
        "✧ Moderation ✧",
        discord.Color.red(),
        "🐕 `/mywarns` — see your active warnings\n"
        "📝 `/warnappeal` — appeal one of your warnings\n"
        "🤫 `/snitch` — send an anonymous, silent alert to the mods\n"
        "📜 `=rule` / `/rule` `<number>` — show a server rule",
        None,
    ),
    (
        "✧ Campus ✧",
        discord.Color.blue(),
        "📚 `=class` / `/class` — look up a BU course from the Bulletin\n"
        "⭐ `=rmp` / `/rmp` — look up a professor on RateMyProfessors\n"
        "🐾 `=club` / `/club` — search for BU clubs on Terrier Central\n"
        "🌦️ `=weather` / `/weather` — today's BU campus forecast\n"
        "🚨 `=emergency` / `/emergency` — show BU emergency contact numbers",
        None,
    ),
    (
        "✧ MBTA ✧",
        discord.Color.green(),
        "🚋 `=mbta` / `/mbta` — check how far Green Line trains are\n"
        "🌈 `=mbtgay` · 🍔 `=mburgta` · 🍺 `=mbeerta` — Pride, Burger & Guinness trains",
        None,
    ),
    (
        "✧ Dining ✧",
        discord.Color.orange(),
        "🍽️ `=dining` / `/dining` `<hall>` — a hall's menu\n"
        "🕒 `=dininghours` / `/dininghours` `<hall>` — a hall's hours for the week\n"
        "🟢 `=diningopen` / `/diningopen` — what's open right now",
        "📖 =help dining for command details",
    ),
    (
        "✧ Quotes ✧",
        discord.Color.teal(),
        "💬 `=quote` / `/quote` — quote pic of a message\n"
        "📖 `=quotebook` / `/quotebook` — browse the server's quote book",
        "📖 =help quote for command details",
    ),
    (
        "✧ Reminders ✧",
        discord.Color.gold(),
        "⏰ `=reminder` / `/reminder` `<when> <message>` — ping + DM later\n"
        "📋 `=reminderview` / `/reminderview` — see your upcoming reminders\n"
        "🗑️ `=remindercancel` / `/remindercancel` — pick one to cancel",
        "📖 =help reminder for command details",
    ),
    (
        "✧ Squad Ping ✧",
        discord.Color.magenta(),
        "**Make your own group for classes, hobbies, meetups, and more!**\n"
        "📋 `=squadpinglist` / `/squadpinglist` `[name]` — see the squads, or who's in one\n"
        "➕ `=squadpingmanage` / `/squadpingmanage` `add|remove <name>` — join or leave a squad\n"
        "📣 `=squadping` / `/squadping` `<name>` — ping a squad\n"
        "✨ `=squadpingcreate` / `/squadpingcreate` `<name> <description>` — make a squad",
        "📖 =help squadping for command details",
    ),
    (
        "✧ Utilities & Fun ✧",
        discord.Color.purple(),
        "🔒 `=lockin` / `/lockin` — lock yourself out of the server for a set time to focus (can't be undone early)\n"
        "⏳ `=lockinleft` / `/lockinleft` — check how much time is left on your lock-in\n"
        "🥰 `=uwu` / `/uwu` — uwu-ify your own message\n"
        "🫘 `=bean` / `/bean` `<member> <fake rule>` — bean who is misbehaving...\n"
        "🪙 `=coinflip` /`=flip` / `/coinflip` — flip a coin\n"
        "🎉 `=birthday set` / `/birthday set` `<month> <day>` — save your birthday",
        FOOTER_TEXT,
    ),
)

# Detail-page colors match the main list's groups.
TOPIC_COLORS: dict[str, discord.Color] = {
    "squadping": discord.Color.magenta(),
    "dining": discord.Color.orange(),
    "quote": discord.Color.teal(),
    "reminder": discord.Color.gold(),
}

PAGE_ALL = "all"


def _main_embeds() -> list[discord.Embed]:
    embeds = []
    for title, color, text, footer in MAIN_SECTIONS:
        embed = discord.Embed(title=title, description=text, color=color)
        if footer:
            embed.set_footer(text=footer)
        embeds.append(embed)
    return embeds


def _topic_embed(topic: HelpTopic) -> discord.Embed:
    embed = discord.Embed(
        title=topic.title,
        description=topic.description,
        color=TOPIC_COLORS.get(topic.slug, discord.Color.red()),
    )
    for name, value in topic.fields:
        embed.add_field(name=name, value=value, inline=False)
    embed.set_footer(text=FOOTER_TEXT)
    return embed


def _page_payload(page: str) -> tuple[str | None, list[discord.Embed]]:
    """(message text, embeds) for a page: PAGE_ALL or a topic slug."""
    if page == PAGE_ALL:
        return MAIN_HEADER, _main_embeds()
    return None, [_topic_embed(TOPICS_BY_SLUG[page])]


class HelpButton(discord.ui.Button["HelpView"]):
    def __init__(self, page: str, label: str, emoji: str, active: bool):
        super().__init__(
            label=label,
            emoji=emoji,
            style=discord.ButtonStyle.primary if active else discord.ButtonStyle.secondary,
        )
        self.page = page

    async def callback(self, interaction: discord.Interaction) -> None:
        assert self.view is not None
        await self.view.show(interaction, self.page)


class HelpView(discord.ui.View):
    """Buttons under =help: All commands + one per topic page. Only the person
    who ran =help can switch pages."""

    def __init__(self, invoker_id: int, page: str = PAGE_ALL):
        super().__init__(timeout=300)
        self.invoker_id = invoker_id
        self.page = page
        self.message: discord.Message | None = None
        self._build_buttons()

    def _build_buttons(self) -> None:
        self.clear_items()
        self.add_item(HelpButton(PAGE_ALL, "All commands", "🏠", self.page == PAGE_ALL))
        for topic in TOPICS:
            emoji, _, label = topic.title.partition(" ")  # "📣 Squad Ping" -> 📣, "Squad Ping"
            self.add_item(HelpButton(topic.slug, label, emoji, self.page == topic.slug))

    async def show(self, interaction: discord.Interaction, page: str) -> None:
        self.page = page
        self._build_buttons()
        content, embeds = _page_payload(page)
        await interaction.response.edit_message(content=content, embeds=embeds, view=self)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.invoker_id:
            return True
        await interaction.response.send_message(
            "That's someone else's help menu. Run `=help` for your own! 🐾", ephemeral=True
        )
        return False

    async def on_timeout(self) -> None:
        if self.message is None:
            return
        try:
            await self.message.edit(view=None)
        except discord.HTTPException:
            pass


def _normalize_topic(text: str) -> str:
    """`=help /DiningHours` -> `dininghours`."""
    return text.strip().lstrip("=/").strip().lower()


class HelpCog(commands.Cog, name="Help", description="Shows the categorized TerrierBot commands overview."):
    def __init__(self, bot: TerrierBot):
        self.bot: TerrierBot = bot

    async def _topic_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        needle = _normalize_topic(current)
        return [
            app_commands.Choice(name=topic.slug, value=topic.slug)
            for topic in TOPICS
            if needle in topic.slug or any(needle in alias for alias in topic.aliases)
        ]

    async def _send_page(self, ctx: Context, page: str) -> None:
        content, embeds = _page_payload(page)
        view = HelpView(ctx.author.id, page)
        view.message = await ctx.send(content, embeds=embeds, view=view)

    async def _send_topic(self, ctx: Context, topic: str) -> None:
        key = _normalize_topic(topic)
        slug = TOPIC_LOOKUP.get(key)
        if slug is None:
            message = "Didn't find that one."
            close = difflib.get_close_matches(key, list(TOPIC_LOOKUP), n=1, cutoff=0.6)
            if close:
                message += f" Did you mean `{TOPIC_LOOKUP[close[0]]}`?"
            message += f"\nTopics: {TOPIC_LIST}"
            await ctx.send(message, ephemeral=True)
            return
        await self._send_page(ctx, slug)

    @commands.hybrid_command(name="help", description="Show TerrierBot commands, or details on one topic.")
    @app_commands.describe(topic="Optional: squadping, dining, quote or reminder")
    @app_commands.autocomplete(topic=_topic_autocomplete)
    async def help_command(self, ctx: Context, *, topic: str | None = None):
        """Show categorized TerrierBot commands, or `=help <topic>` for details."""
        if topic and topic.strip():
            await self._send_topic(ctx, topic)
            return
        await self._send_page(ctx, PAGE_ALL)