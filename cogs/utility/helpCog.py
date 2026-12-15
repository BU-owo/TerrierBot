import difflib
from dataclasses import dataclass

import discord
from discord import app_commands
from discord.ext import commands
from bot import TerrierBot, Context


async def setup(bot: TerrierBot):
    await bot.add_cog(HelpCog(bot))


# ── Help pages ───────────────────────────────────────────────────────────────
# `=help` posts one small home embed (a category list) with a dropdown under it.
# Picking a category swaps the message to that category's page in place, so the
# command never dumps a wall of text in the channel. `=help <category>` jumps
# straight to a page. Every page is a single embed, so the 1,024-per-field limit
# is easy to stay under.
#
# The order of PAGES below is the order of the home list and the dropdown.


@dataclass(frozen=True)
class HelpPage:
    slug: str
    emoji: str
    label: str
    blurb: str  # one line for the home list and the dropdown (max 100 characters)
    color: discord.Color
    fields: tuple[tuple[str, str], ...]
    description: str = ""
    aliases: tuple[str, ...] = ()  # extra names that open the page (its commands, plurals)


PAGES: tuple[HelpPage, ...] = (
    HelpPage(
        slug="moderation",
        emoji="🛡️",
        label="Moderation",
        blurb="warnings, appeals, rules",
        color=discord.Color.red(),
        fields=(
            (
                "Commands",
                "🐕 `/mywarns` — see your active warnings\n"
                "📝 `/warnappeal` — appeal one of your warnings\n"
                "🤫 `/snitch` — send an anonymous, silent alert to the mods\n"
                "📜 `=rule` / `/rule` `<number>` — show a server rule",
            ),
        ),
        aliases=("mod", "warns", "mywarns", "warnappeal", "snitch", "rule", "rules"),
    ),
    HelpPage(
        slug="campus",
        emoji="🎓",
        label="Campus",
        blurb="classes, profs, clubs, weather, emergency",
        color=discord.Color.blue(),
        fields=(
            (
                "Commands",
                "📚 `=class` / `/class` — look up a BU course from the Bulletin\n"
                "⭐ `=rmp` / `/rmp` — look up a professor on RateMyProfessors\n"
                "🐾 `=club` / `/club` — search for BU clubs on Terrier Central\n"
                "🌦️ `=weather` / `/weather` — today's BU campus forecast\n"
                "🚨 `=emergency` / `/emergency` — show BU emergency contact numbers",
            ),
        ),
        aliases=("class", "rmp", "club", "clubs", "weather", "emergency"),
    ),
    HelpPage(
        slug="fun",
        emoji="🎉",
        label="Fun & Utilities",
        blurb="lock-in, uwu, coinflip, birthdays",
        color=discord.Color.purple(),
        fields=(
            (
                "Commands",
                "🔒 `=lockin` / `/lockin` — lock yourself out of the server for a set time to focus (can't be undone early)\n"
                "⏳ `=lockinleft` / `/lockinleft` — check how much time is left on your lock-in\n"
                "🥰 `=uwu` / `/uwu` — uwu-ify your own message\n"
                "🫘 `=bean` / `/bean` `<member> <fake rule>` — bean who is misbehaving...\n"
                "🪙 `=coinflip` /`=flip` / `/coinflip` — flip a coin\n"
                "🎉 `=birthday set` / `/birthday set` `<month> <day>` — save your birthday",
            ),
        ),
        aliases=(
            "utilities", "utility", "lockin", "lockinleft", "uwu", "bean",
            "coinflip", "flip", "birthday", "birthdays",
        ),
    ),
    HelpPage(
        slug="mbta",
        emoji="🚋",
        label="MBTA",
        blurb="Green Line times + the fun trains",
        color=discord.Color.green(),
        fields=(
            (
                "Commands",
                "🚋 `=mbta` / `/mbta` — check how far Green Line trains are\n"
                "🌈 `=mbtgay` / `/mbtgay` — track down the MBTA Pride Train\n"
                "🍔 `=mburgta` / `/mburgta` — track down the MBTA Burger Train\n"
                "🍺 `=mbeerta` / `/mbeerta` — track down the MBTA Guinness Train",
            ),
        ),
        aliases=("mbtgay", "mburgta", "mbeerta", "train", "trains"),
    ),
    HelpPage(
        slug="quote",
        emoji="💬",
        label="Quote book",
        blurb="quote pics + the server's quote book",
        color=discord.Color.teal(),
        description=(
            "Turn a message into a quote image, then save the good ones to the server's book.\n"
            "Every command works with `=` or `/`."
        ),
        fields=(
            (
                "Making a quote",
                "1️⃣ `=quote [link or ID]`\n"
                "▸ or just reply to a message with `=quote`\n"
                "2️⃣ Pick a look with the buttons\n"
                "▸ Classic · Sunset · Last words · Greentext\n"
                "3️⃣ Hit 📖 **Add to Quote Book** to save it\n"
                "▸ it's saved in the style that's showing",
            ),
            (
                "Browsing the book",
                "`=quotebook`\n"
                "▸ flip through the book, newest first (only you see it)\n"
                "`=quotebook random`\n"
                "▸ post a random quote\n"
                "`=quotebook 12`\n"
                "▸ post entry #12\n"
                "`=quotebook @someone`\n"
                "▸ post a random quote by them",
            ),
            (
                "Removing a quote",
                "Hit the 🗑️ **Delete** button on an entry. The person quoted, whoever added it, or a mod can do it.",
            ),
        ),
        aliases=("quotebook", "quotes"),
    ),
    HelpPage(
        slug="squadping",
        emoji="📣",
        label="Squad Ping",
        blurb="your own pingable groups",
        color=discord.Color.magenta(),
        description=(
            "Pingable groups anyone can make, no roles needed. Join a squad, then ping everyone in it.\n"
            "Every command works with `=` or `/`."
        ),
        fields=(
            (
                "Commands",
                "📋 `=squadpinglist [name]`\n"
                "▸ see every squad, or who's in one\n"
                "➕ `=squadpingmanage add|remove <name>`\n"
                "▸ join or leave a squad\n"
                "📣 `=squadping <name>`\n"
                "▸ ping the squad\n"
                "✨ `=squadpingcreate <name> <description>`\n"
                "▸ make a new squad",
            ),
            (
                "Try it",
                "1️⃣ `=squadpingcreate boardgames weekly game night`\n"
                "2️⃣ `=squadpingmanage add boardgames`\n"
                "3️⃣ `=squadpinglist boardgames` to see who's in\n"
                "4️⃣ `=squadping boardgames` to ping them",
            ),
        ),
        aliases=("squadpinglist", "squadpingmanage", "squadpingcreate", "squad", "squads"),
    ),
    HelpPage(
        slug="dining",
        emoji="🍽️",
        label="Dining",
        blurb="menus, hours, what's open",
        color=discord.Color.orange(),
        description=(
            "Menus, hours and what's open right now at BU Dining.\n"
            "Every command works with `=` or `/`."
        ),
        fields=(
            (
                "Commands",
                "🍽️ `=dining <hall> [meal] [day] [diet]`\n"
                "▸ a hall's menu\n"
                "🕒 `=dininghours <hall>`\n"
                "▸ a hall's hours for the week\n"
                "🟢 `=diningopen [area]`\n"
                "▸ what's open right now",
            ),
            (
                "Options",
                "**hall** · `marciano` `warren` `west` `fenway`\n"
                "**meal** · `breakfast` `brunch` `lunch` `dinner` (default: current or next)\n"
                "**day** · `today` `tomorrow` (default: today)\n"
                "**diet** · `vegan` `vegetarian` `gluten-free` `halal`\n"
                "**area** · `Central` `East` `West` `Fenway` (for `diningopen`)\n"
                "\n"
                "Shortcuts: `vg` `veg` `gf`. Fenway's menu lives on Sodexo's site, so `=dining fenway` gives you a link.",
            ),
            (
                "Examples",
                "`=dining warren dinner tomorrow vegan`\n"
                "▸ Warren's vegan dinner, tomorrow\n"
                "`=dininghours marciano`\n"
                "▸ Marciano's hours this week\n"
                "`=diningopen East`\n"
                "▸ what's open on East campus now",
            ),
        ),
        aliases=("dininghours", "diningopen", "dining hall", "dining halls"),
    ),
    HelpPage(
        slug="reminder",
        emoji="⏰",
        label="Reminders",
        blurb="ping + DM later",
        color=discord.Color.gold(),
        description=(
            "I'll ping you in the channel and DM you when it's time.\n"
            "Every command works with `=` or `/`."
        ),
        fields=(
            (
                "Commands",
                "⏰ `=reminder <when> <message>`\n"
                "▸ set one\n"
                "📋 `=reminderview`\n"
                "▸ see your upcoming reminders\n"
                "🗑️ `=remindercancel`\n"
                "▸ pick one to cancel",
            ),
            (
                "Saying when (Eastern time)",
                "**In a while** · `30m` `2h` `1d 3h` `in 2 hours 15 minutes`\n"
                "**At a time** · `3pm` `tomorrow 9:30am` `oct 15 6pm` `2026-10-15 18:00`",
            ),
            (
                "Examples",
                "`=reminder 2h take laundry out`\n"
                "`=reminder \"tomorrow 9am\" submit the form`\n"
                "▸ with `=`, put the time in quotes if it has spaces",
            ),
        ),
        aliases=("reminders", "reminderview", "remindercancel"),
    ),
)

HOME = "home"
FOOTER_TEXT = "⋆⁺₊✧ ✧₊⁺⋆ — woof! — ⋆⁺₊✧ ✧₊⁺⋆"
HELP_TIMEOUT_SECONDS = 180  # idle time before the help message cleans itself up

PAGES_BY_SLUG: dict[str, HelpPage] = {p.slug: p for p in PAGES}

# Every name that opens a page -> that page's slug.
PAGE_LOOKUP: dict[str, str] = {}
for _page in PAGES:
    PAGE_LOOKUP[_page.slug] = _page.slug
    for _alias in _page.aliases:
        PAGE_LOOKUP[_alias] = _page.slug

PAGE_LIST = ", ".join(f"`{p.slug}`" for p in PAGES)


def _normalize_topic(text: str) -> str:
    """`=help /DiningHours` -> `dininghours`."""
    return text.strip().lstrip("=/").strip().lower()


def _home_embed() -> discord.Embed:
    lines = "\n".join(f"{p.emoji} **{p.label}** — {p.blurb}" for p in PAGES)
    embed = discord.Embed(
        title="🐾 TerrierBot Commands 🐾",
        description=(
            "Use the `=` prefix or `/` slash commands where available!\n"
            "Pick a category below to see its commands, or try `=help dining`.\n\n"
            f"{lines}"
        ),
        color=discord.Color.red(),
    )
    embed.set_footer(text=FOOTER_TEXT)
    return embed


def _page_embed(page: HelpPage) -> discord.Embed:
    embed = discord.Embed(
        title=f"{page.emoji} {page.label}",
        description=page.description or None,
        color=page.color,
    )
    for name, value in page.fields:
        embed.add_field(name=name, value=value, inline=False)
    embed.set_footer(text=FOOTER_TEXT)
    return embed


def _embed_for(slug: str) -> discord.Embed:
    return _home_embed() if slug == HOME else _page_embed(PAGES_BY_SLUG[slug])


class HelpSelect(discord.ui.Select["HelpView"]):
    def __init__(self, current: str):
        options = [
            discord.SelectOption(
                label="Home", value=HOME, emoji="🏠", description="Back to the category list",
                default=current == HOME,
            )
        ]
        options += [
            discord.SelectOption(
                label=p.label, value=p.slug, emoji=p.emoji, description=p.blurb,
                default=current == p.slug,
            )
            for p in PAGES
        ]
        super().__init__(placeholder="Pick a category…", options=options, min_values=1, max_values=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        assert self.view is not None
        await self.view.show(interaction, self.values[0])


class HelpView(discord.ui.View):
    """The dropdown under =help. Only the person who ran =help can use it, and
    the whole message deletes itself after a few idle minutes."""

    def __init__(self, invoker_id: int, page: str = HOME):
        super().__init__(timeout=HELP_TIMEOUT_SECONDS)
        self.invoker_id = invoker_id
        self.page = page
        self.message: discord.Message | None = None
        self.add_item(HelpSelect(page))

    async def show(self, interaction: discord.Interaction, page: str) -> None:
        self.page = page
        self.clear_items()
        self.add_item(HelpSelect(page))
        await interaction.response.edit_message(embed=_embed_for(page), view=self)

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
            await self.message.delete()
        except discord.HTTPException:
            # Can't delete (e.g. a slash response past its 15-minute window):
            # at least take the dropdown away.
            try:
                await self.message.edit(view=None)
            except discord.HTTPException:
                pass


class HelpCog(commands.Cog, name="Help", description="Shows the categorized TerrierBot commands overview."):
    def __init__(self, bot: TerrierBot):
        self.bot: TerrierBot = bot

    async def _topic_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        needle = _normalize_topic(current)
        return [
            app_commands.Choice(name=f"{p.emoji} {p.label}", value=p.slug)
            for p in PAGES
            if needle in p.slug or needle in p.label.lower() or any(needle in alias for alias in p.aliases)
        ]

    async def _send_page(self, ctx: Context, page: str) -> None:
        view = HelpView(ctx.author.id, page)
        view.message = await ctx.send(embed=_embed_for(page), view=view)

    async def _send_topic(self, ctx: Context, topic: str) -> None:
        key = _normalize_topic(topic)
        slug = PAGE_LOOKUP.get(key)
        if slug is None:
            message = "Didn't find that one."
            close = difflib.get_close_matches(key, list(PAGE_LOOKUP), n=1, cutoff=0.6)
            if close:
                message += f" Did you mean `{PAGE_LOOKUP[close[0]]}`?"
            message += f"\nCategories: {PAGE_LIST}"
            await ctx.send(message, ephemeral=True)
            return
        await self._send_page(ctx, slug)

    @commands.hybrid_command(name="help", description="Show what TerrierBot can do, or details on one category.")
    @app_commands.describe(topic="Optional: a category like dining, quote, reminder or squadping")
    @app_commands.autocomplete(topic=_topic_autocomplete)
    async def help_command(self, ctx: Context, *, topic: str | None = None):
        """Show TerrierBot's categories, or `=help <category>` to jump to one."""
        if topic and topic.strip():
            await self._send_topic(ctx, topic)
            return
        await self._send_page(ctx, HOME)
