import discord
from discord.ext import commands
from bot import TerrierBot, Context


async def setup(bot: TerrierBot):
    await bot.add_cog(HelpCog(bot))


class HelpCog(commands.Cog, name="Help", description="Shows the categorized TerrierBot commands overview."):
    def __init__(self, bot: TerrierBot):
        self.bot: TerrierBot = bot

    @commands.command(name="help")
    async def help_command(self, ctx: Context):
        """Show categorized TerrierBot commands."""
        embed = discord.Embed(
            title="🐾 TerrierBot Commands 🐾",
            description="Use the `=` prefix or `/` slash commands where available!",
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
            name="──── ⋆⁺₊✧✧₊⁺⋆ ────\n✧ Campus & Transit ✧",
            value=(
                "📚 `=class` / `/class` — look up a BU course from the Bulletin\n"
                "⭐ `=rmp` / `/rmp` — look up a professor on RateMyProfessors\n"
                "🐾 `=club` / `/club` — search for BU clubs on Terrier Central\n"
                "🚋 `=mbta` / `/mbta` — check how far Green Line trains are\n"
                "🌈 `=mbtgay` / `/mbtgay` — track down the MBTA Pride Train\n"
                "🍔 `=mburgta` / `/mburgta` — track down the MBTA Burger Train\n"
                "🍺 `=mbeerta` / `/mbeerta` — track down the MBTA Guinness Train\n"
                "🌦️ `=weather` / `/weather` — today's BU campus forecast\n"
                "🍽️ `=dining` / `/dining` `<hall> [meal] [day] [diet]` — a dining hall's menu (marciano, warren, west, fenway); diet = vegan, vegetarian, gluten-free or halal\n"
                "🕒 `=dininghours` / `/dininghours` `<hall>` — a dining hall's hours for the week\n"
                "🟢 `=diningopen` / `/diningopen` `[area]` — which BU dining spots are open right now\n"
                "🚨 `=emergency` / `/emergency` — show BU emergency contact numbers"
            ),
            inline=False,
        )

        embed.add_field(
            name="──── ⋆⁺₊✧✧₊⁺⋆ ────\n✧ Utilities & Fun ✧",
            value=(
                "📣 @Eventee, @Foodee, @StudyBuddy & co. — ping them directly! Max one ping-role ping every 30 min, or it's a 30-min timeout\n"
                "🔒 `=lockin` / `/lockin` — lock yourself out of the server for a set time to focus (can't be undone early)\n"
                "⏳ `=lockinleft` / `/lockinleft` — check how much time is left on your lock-in\n"
                "🥰 `=uwu` / `/uwu` — uwu-ify your own message\n"
                "🫘 `=bean` / `/bean` `<member> <fake rule>` — bean who is misbehaving...\n"
                "🎁 `=advent` / `/advent` `[day]` — see an owodvent calendar gift (today's once opened, or a past day)\n"
                "💬 `=quote` / `/quote` `[link or ID]` — quote pic of a message (or reply with `=quote`); 📖 adds it to the server book, browse with `/quotebook`\n"
                "🪙 `=coinflip` / `/coinflip` — flip a coin, heads or tails (`=flip` works too)\n"
                "⏰ `=reminder` / `/reminder` `<when> <message>` — ping + DM later. `<when>` = a duration (`2h`, `1d 3h`) or Eastern time (`3pm`, `tomorrow 9am`); quote it with `=` if it has spaces\n"
                "📋 `=reminderview` / `/reminderview` — see your upcoming reminders\n"
                "🗑️ `=remindercancel` / `/remindercancel` — pick one of your reminders to cancel"
            ),
            inline=False,
        )

        embed.add_field(
            name="──── ⋆⁺₊✧✧₊⁺⋆ ────\n✧ Squad Ping ✧",
            value=(
                "**Make your own group for classes, hobbies, meetups, and more!**\n"
                "1️⃣ See the squads: `/squadpinglist` or `=squadpinglist` (add a name to see who's in it)\n"
                "2️⃣ Join a squad: `/squadpingmanage add <name>` or `=squadpingmanage add <name>`\n"
                "3️⃣ Ping the squad: `/squadping <name>` or `=squadping <name>`\n"
                "4️⃣ Create your own squad: `/squadpingcreate <name> <description>` or `=squadpingcreate <name> <description>`"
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

        embed.set_footer(text="⋆⁺₊✧ ✧₊⁺⋆ — woof! — ⋆⁺₊✧ ✧₊⁺⋆")

        await ctx.send(embed=embed)