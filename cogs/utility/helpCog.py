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

        page = TOPICS_BY_SLUG[slug]
        embed = discord.Embed(title=page.title, description=page.description, color=discord.Color.red())
        for name, value in page.fields:
            embed.add_field(name=name, value=value, inline=False)
        embed.set_footer(text=FOOTER_TEXT)
        await ctx.send(embed=embed)

    @commands.hybrid_command(name="help", description="Show TerrierBot commands, or details on one topic.")
    @app_commands.describe(topic="Optional: squadping, dining, quote or reminder")
    @app_commands.autocomplete(topic=_topic_autocomplete)
    async def help_command(self, ctx: Context, *, topic: str | None = None):
        """Show categorized TerrierBot commands, or `=help <topic>` for details."""
        if topic and topic.strip():
            await self._send_topic(ctx, topic)
            return

        embed = discord.Embed(
            title="🐾 TerrierBot Commands 🐾",
            description=(
                "Use the `=` prefix or `/` slash commands where available!\n"
                "Want details? Try `=help squadping`, `dining`, `quote` or `reminder`."
            ),
            color=discord.Color.red(),
        )

        embed.add_field(
            name="──── ⋆⁺₊✧✧₊⁺⋆ ────\n✧ Moderation ✧",
            value=(
                "🐕 `/mywarns` — see your active warnings\n"
                "📝 `/warnappeal` — appeal one of your warnings\n"
                "🤫 `/snitch` — send an anonymous, silent alert to the mods\n"
                "📜 `=rule` / `/rule` `<number>` — show a server rule"
            ),
            inline=False,
        )

        embed.add_field(
            name="──── ⋆⁺₊✧✧₊⁺⋆ ────\n✧ Campus ✧",
            value=(
                "📚 `=class` / `/class` — look up a BU course from the Bulletin\n"
                "⭐ `=rmp` / `/rmp` — look up a professor on RateMyProfessors\n"
                "🐾 `=club` / `/club` — search for BU clubs on Terrier Central\n"
                "🌦️ `=weather` / `/weather` — today's BU campus forecast\n"
                "🚨 `=emergency` / `/emergency` — show BU emergency contact numbers"
            ),
            inline=False,
        )

        embed.add_field(
            name="──── ⋆⁺₊✧✧₊⁺⋆ ────\n✧ MBTA ✧",
            value=(
                "🚋 `=mbta` / `/mbta` — check how far Green Line trains are\n"
                "🌈 `=mbtgay` / `/mbtgay` — Pride Train\n"
                "🍔 `=mburgta` / `/mburgta` — Burger Train\n"
                "🍺 `=mbeerta` / `/mbeerta` — Guinness Train"
            ),
            inline=False,
        )

        embed.add_field(
            name="──── ⋆⁺₊✧✧₊⁺⋆ ────\n✧ Dining ✧",
            value=(
                "🍽️ `=dining` / `/dining` `<hall>` — a hall's menu\n"
                "🕒 `=dininghours` / `/dininghours` `<hall>` — a hall's hours for the week\n"
                "🟢 `=diningopen` / `/diningopen` — what's open right now\n"
                "\n"
                "📖 `=help dining` for command details"
            ),
            inline=False,
        )

        embed.add_field(
            name="──── ⋆⁺₊✧✧₊⁺⋆ ────\n✧ Utilities & Fun ✧",
            value=(
                "🔒 `=lockin` / `/lockin` — lock yourself out of the server for a set time to focus (can't be undone early)\n"
                "⏳ `=lockinleft` / `/lockinleft` — check how much time is left on your lock-in\n"
                "🥰 `=uwu` / `/uwu` — uwu-ify your own message\n"
                "🫘 `=bean` / `/bean` `<member> <fake rule>` — bean who is misbehaving...\n"
                "🪙 `=coinflip` /`=flip` / `/coinflip` — flip a coin"
            ),
            inline=False,
        )

        embed.add_field(
            name="──── ⋆⁺₊✧✧₊⁺⋆ ────\n✧ Quotes ✧",
            value=(
                "💬 `=quote` / `/quote` — quote pic of a message\n"
                "📖 `=quotebook` / `/quotebook` — browse the server's quote book\n"
                "\n"
                "📖 `=help quote` for command details"
            ),
            inline=False,
        )

        embed.add_field(
            name="──── ⋆⁺₊✧✧₊⁺⋆ ────\n✧ Reminders ✧",
            value=(
                "⏰ `=reminder` / `/reminder` `<when> <message>` — ping + DM later\n"
                "📋 `=reminderview` / `/reminderview` — see your upcoming reminders\n"
                "🗑️ `=remindercancel` / `/remindercancel` — pick one to cancel\n"
                "\n"
                "📖 `=help reminder` for command details"
            ),
            inline=False,
        )

        embed.add_field(
            name="──── ⋆⁺₊✧✧₊⁺⋆ ────\n✧ Squad Ping ✧",
            value=(
                "**Make your own group for classes, hobbies, meetups, and more!**\n"
                "📋 `=squadpinglist` / `/squadpinglist` `[name]` — see the squads, or who's in one\n"
                "➕ `=squadpingmanage` / `/squadpingmanage` `add|remove <name>` — join or leave a squad\n"
                "📣 `=squadping` / `/squadping` `<name>` — ping a squad\n"
                "✨ `=squadpingcreate` / `/squadpingcreate` `<name> <description>` — make a squad\n"
                "\n"
                "📖 `=help squadping` for command details"
            ),
            inline=False,
        )

        embed.add_field(
            name="──── ⋆⁺₊✧✧₊⁺⋆ ────\n✧ Birthdays ✧",
            value=(
                "🎉 `=birthday set` / `/birthday set` `<month> <day>` — save your birthday"
            ),
            inline=False,
        )

        embed.set_footer(text=FOOTER_TEXT)

        await ctx.send(embed=embed)