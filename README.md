# TerrierBot

TerrierBot is the Discord bot for the Terrier Hub community at Boston University. It combines campus-specific utilities, community tools, and moderation helpers into one bot that can be used with either the `=` prefix or the `/` slash-command system.

## What TerrierBot can do

TerrierBot currently supports:

- BU course and department lookups through the `class` and `search` features
- BU club discovery through `club`
- RateMyProfessors lookups through `rmp`
- Live MBTA Green Line ETA checks through `mbta`, plus MBTA Pride Train (car #3706) tracking through `mbtgay`, and Burger Train (cars #3804 and #3855, a Double Cheeseburger when both are out) tracking through `mburgta`, and Guinness Train (cars #3712 and #3671, ALCOHOLIC BEHAVIOR when both are out) tracking through `mbeerta`
- BU campus weather (current conditions + today's forecast, in °F and °C) through `weather`, sourced from the National Weather Service, plus an automatic daily 9 AM post
- BU emergency contact numbers through `emergency`
- BU dining hall menus through `dining`, weekly hall hours through `dininghours`, and what's open right now through `diningopen`, read from bu.edu/dining (cached; allergen info is relayed, not authoritative)
- Community features such as `hello`, `goodbye`, `love`, `banner`, `boost`, and `pride`
- Anonymous feedback and moderation tools such as `feedbacksetup`, `warn`, `warncount`, `warninfo`, `mywarns`, and `warnremove`
- A shared moderation case log across kicks, timeouts, and bans, viewable per-member with `modlogs`
- Server management features such as the starboard, Positivity Tuesday automation, directly-pingable community roles (rate-limited to one ping per member per 30 minutes, with an automatic 30-minute timeout for repeats), and preset reaction roles through `reactionrole`
- Self-service role removal through `leavepolitics`, a mod-reviewed application flow for the #politics channel through `joinpolitics`, and mod-initiated removal through `kickpolitics`
- Anonymous mod-only votes on any proposal, with a time limit, through `modvote`
- Member-submitted reports to mods through `snitch`
- A button + modal ban-appeal flow in a dedicated appeals server, forwarding appeals to the mod log
- Permanent warnings (no auto-expiry) with a `warnappeal` select-and-modal flow for mods to accept/reject
- Self-service birthday tracking through `birthday`, with automatic daily role assignment/removal and a server announcement
- Roleless, self-service "squad ping" lists through `squadpingcreate`, letting anyone spin up a new opt-in ping group and join/leave/ping it with `squadpingmanage` and `squadping`
- Automatic class chat discovery: mentioning a BU class code (e.g. "CH 109") points members to that class's forum thread, or spins one up automatically once a code comes up enough
- Reminders through `reminder` (ping in-channel + DM, set by duration like `2h` or by Eastern Time date/time like `tomorrow 9am`), viewable with `reminderview`
- Server rule lookup through `rule`, showing a single rule by number or the full numbered list
- Silent message-edit tracking, viewable on demand by mods through `viewedits` (reply, ID, or link) without auto-posting every edit to the logs
- Thanksgiving thank-you form through `thankyou`: posts an embed whose button opens a pop-up Discord form (their name, why you're thankful, optional sign-off). Submissions are saved, appended to the Google Sheet when `sheets_service_account.json` is present, and exportable as CSV with `thankfulexport`
- Thanksgiving week nudges: very active chatters get a playful reminder with a button that opens the thank-you form (runs through Friday 11/27 at noon ET)
- New Year's resolutions through `resolutionsetup`: an embed whose button opens a private form (your 2027 resolution, plus an optional message to future you), editable until Jan 15, 2027 and saved for a December follow-up
- December owodvent calendar: a daily gift embed whose first clicker reveals that day's picture (images come from a mod upload channel), with past days viewable through `advent`
- "Make it a Quote" through `quote`: renders any message as a shareable quote image, with buttons to swap between Classic, Sunset, Last words (gravestone), and Greentext styles (fonts bundled in `assets/fonts/`, DejaVu license)
- Full member export through `exportall`: a CSV of every member's names, roles, join date and message activity level, DMed to the mod who ran it
- Mod self-lock-in through `modlockin`/`modlockinstop`: messages sent outside the mod category get deleted and publicly reposted (webhook, their name/pfp) as a callout until time's up or they cancel it

## Requirements

Before running TerrierBot, make sure you have:

- Python 3.11+ recommended
- A Discord bot application created in the Discord developer portal
- A bot token available either from a `token.txt` file or the `DISCORD_TOKEN` environment variable
- The necessary bot permissions and intents enabled for your server

## Installation

1. Clone or download this repository.
2. Open a terminal in the project folder.
3. Create and activate a virtual environment:

```bash
python -m venv venv

# Windows
venv\Scripts\activate

# macOS / Linux
source venv/bin/activate
```

4. Install the required dependencies:

```bash
pip install -r requirements.txt
```

## Discord bot setup

1. Go to the Discord developer portal and create a new application.
2. Open the Bot tab and create a bot user.
3. Copy the bot token and store it in one of these places:
   - `token.txt` in the project root, or
   - the environment variable `DISCORD_TOKEN`
4. In the Bot settings, enable the intents needed by the bot, including Server Members Intent and Message Content Intent.
5. Generate an invite URL under OAuth2 > URL Generator with the bot scope and the permissions your server needs.
6. Invite the bot to the target server.

## Running the bot

From the project folder, start the bot with:

```bash
# Windows
venv\Scripts\activate
python bot.py
```

```bash
# macOS / Linux
source venv/bin/activate
python bot.py
```

Slash commands now sync automatically on startup for joined guilds. If needed, an owner can still run `=sync` as a manual fallback.

## Command reference

Most commands support the `=` prefix, and many also support slash commands. The built-in `=help` command provides a quick overview inside Discord.

### Campus and BU tools

| Command | Description |
| --- | --- |
| `=class` / `/class` | Look up BU Bulletin course information |
| `=club` / `/club` | Search Terrier Central clubs |
| `=rmp` / `/rmp` | Search RateMyProfessors for a BU instructor |
| `=search` / `/search` | Search BU courses by school, department, or HUB units |
| `=mbta` / `/mbta` | Check live MBTA Green Line ETAs |
| `=mbtgay` / `/mbtgay` | Track the MBTA Pride Train (Green Line car #3706), if it's currently running |
| `=mburgta` / `/mburgta` | Track the MBTA Burger Trains (Green Line cars #3804 and #3855), if they're currently running — shows a Double Cheeseburger when both are out |
| `=mbeerta` / `/mbeerta` | Track the MBTA Guinness Trains (Green Line cars #3712 and #3671), if they're currently running — shows ALCOHOLIC BEHAVIOR when both are out |
| `=weather` / `/weather` | Show current conditions and today's forecast for BU campus (°F/°C), from the National Weather Service |
| `=emergency` / `/emergency` | Show BU emergency contact numbers |
| `=dining` / `/dining` `<hall> [meal] [today\|tomorrow] [diet]` | Show a dining hall's menu (`marciano`, `warren`, `west`, `fenway`) as compact per-station highlights (condiments hidden, build-your-own stations on one line). Pick a station to see everything it has, or toggle Details (tags, calories, allergens) / allergens; switch meal or day. `diet` = `vegan`, `vegetarian`, `gluten-free` or `halal` shows only those items. Fenway links to Sodexo's site |
| `=dininghours` / `/dininghours` `<hall>` | Show a dining hall's posted hours for the next 7 days (`marciano`, `warren`, `west`), with days that share a schedule grouped together |
| `=diningopen` / `/diningopen` `[area]` | Show what's open right now: the dining halls first, then everything else grouped by closing time. Filter by area (`Central`, `East`, `West`, `Fenway`) with the argument or the dropdown |

### Community and fun

| Command | Description |
| --- | --- |
| `=hello` / `/hello` | Say hello to the bot |
| `=goodbye` / `/goodbye` | Say goodbye to the bot |
| `=love` / `/love` | Share some Terrier love |
| `=banner` / `/banner` | Learn about banner submissions |
| `=boost` / `/boost` | See server boost perks |
| `=pride` / `/pride` | Send a Pride message |
| `=bean <member> <fake rule>` / `/bean` | A joke ban: posts a fake "Member beaned" embed, pings the target, and tracks how many times they've been beaned (nothing actually happens; 30s cooldown) |
| `=roleboost` / `/roleboost` | Give a booster a role tied to their booster status (booster-role required) |
| `=starleaderboard` / `/starleaderboard` | Show the most-starred posts |
| `/snitch` | Send a report to the mods, with optional context |
| `=birthday` | Show your own saved birthday |
| `=birthday set` / `/birthday set` | Save (or update) your birthday |
| `=birthday get` / `/birthday get` | Look up your own or another member's birthday |
| `=birthday remove` / `/birthday remove` | Remove your saved birthday (mods can pass a `user` to remove someone else's) |
| `=birthday nearest` / `/birthday nearest` | Show birthdays coming up in the next two weeks |
| `/birthday export` | Export every saved birthday to a text file (mod role required) |
| `/birthday override` | Set another member's birthday (mod role required) |
| `=squadpingcreate <name> <description>` / `/squadpingcreate` | Create a new roleless squad-ping list |
| `=squadpinglist` / `/squadpinglist [name]` | List every squad-ping list, or pass a name to see that squad's members without pinging them |
| `=squadpingmanage <add\|remove> <name>` / `/squadpingmanage` | Join or leave a squad-ping list |
| `=squadping <name>` / `/squadping` | Ping everyone on a squad-ping list you're a member of (30s per-user cooldown) |
| `=squadpingdelete <name>` / `/squadpingdelete` | Permanently delete a squad-ping list (mod role required) |
| `=rule [number]` / `/rule [number]` | Show a server rule by number, or the full numbered list if left blank |
| `=advent [day]` / `/advent [day]` | Show an owodvent calendar picture: today's once it's been opened, or any past December day (autocomplete lists the ones available) |
| `=quote [link or ID]` / `/quote message:` | Turn a message into a 1200x630 quote image. Reply to a message with `=quote`, or pass a message link (any channel in the server you and the bot can read) or an ID from the current channel. Buttons under the image re-render it as Classic, Sunset, Last words, or Greentext (only whoever ran it can switch; buttons expire after 10 min). Anyone can tap 📖 Add to Quote Book to add it to the server's numbered quote book. Browse the book with `/quotebook` (newest first, only you can flip, private for slash), or post one publicly with `/quotebook quote:` (autocomplete: 🎲 random, or search by number, name, or text) / `=quotebook random`, `=quotebook 12`, `=quotebook @user`. The quoted person, whoever added it, or a mod can delete a book entry; numbers aren't reused |
| `=coinflip` / `=flip` / `/coinflip` | Flip a coin: posts Heads or Tails with a coin picture (images in `assets/coinflip/`) |
| `=adventpost <day>` / `/adventpost day:` | Post a test gift for any day (0-31) right now in the test channel, bypassing the schedule. Day 0 is a reserved test day (upload captioned `0 test`). Test gifts and their reveals stay in the test channel and don't touch the real calendar (mod role required) |
| *(no command)* owodvent calendar | Every December day, a "Click to Open Gift" embed is posted at a random time between 9 AM and 7 PM ET once chat is active (5+ messages in 10 min), or at 6:30 PM regardless. First click wins and reveals that day's picture from the upload channel; unopened gifts are reposted every 20 min, up to 3 times |
| *(no command)* Class of 2031 welcome | When a member who joined at or after 4:00 PM EST on Dec 14, 2026 has both the Class of 2031 role and the required second role (and has finished membership screening), the bot posts "Congratulations @member! Welcome to Boston University class of 2031! 🐾 🎉" in the admits channel (once per member per bot run) |
| *(no command)* Class of 2031 decision countdown | On Dec 14, 2026, posts a countdown embed in the admits channel every 10 minutes from 2:00 to 4:00 PM ET, each with a message and the time left (plus a live-updating Discord timestamp). After a reload, a slot missed by up to 9 minutes still posts |

### Moderation, feedback, and management

| Command | Description |
| --- | --- |
| `=positivity` / `/positivity ...` | Configure Positivity Tuesday automation (Manage Server required) |
| `=feedbacksetup` / `/feedbacksetup` | Post the anonymous feedback prompt |
| `/starboard ...` | Configure the starboard (Manage Server required) |
| `/thankyou` | Post the Thanksgiving thank-you form embed with a "Write a Thank You" button (Manage Server required). Submitters get an ephemeral confirmation and can submit as many as they want |
| `/resolutionsetup` | Post the New Year's resolution embed in the current channel (mod role required). Its button opens a private form that members can reopen to edit until Jan 15, 2027 at 11:59 PM ET. Entries are kept in `~/terrierbot_data/resolutions.db` |
| `=resolutiontest` | DM yourself your own saved resolution, to test the December follow-up (owner only) |
| `/thankfulexport` | Download every thank-you submission as a CSV in the Google Sheet's column order (Manage Server required) |
| *(no command)* Thanksgiving nudges | Through Fri 11/27 at noon ET, a member who sends 10+ messages within 10 minutes gets a reply nudging them to fill out the thank-you form, with a "Write a Thank You" button that opens it directly (once per member per day, at most one nudge per channel every 5 minutes, mod/log category excluded). Turns itself off after the event |
| *(no command)* `@Eventee`, `@Foodee`, etc. | Community ping roles are pinged directly. Pinging any of them again within 30 minutes of your last ping (even a different role) deletes the message and auto-times-out the member for 30 minutes (mods and Support exempt) |
| `/pollee message:` | Ping the Pollee role with a message (restricted to a specific role) |
| `/reactionrole <preset>` | Post a reaction role message from a preset (Manage Roles required) |
| `=warn` / `/warn` | Warn a member |
| `=warncount` / `/warncount` | List active warnings |
| `=warninfo` / `/warninfo` | Show a user's warning history |
| `=mywarns` / `/mywarns` | Show your own active warnings |
| `=warnremove` / `/warnremove` | Remove a warning |
| `/warnnullify warn_id: reason:` | Permanently and irreversibly delete a warning by ID — unlike `/warnremove`, this can't be undone (mod role required) |
| `/warnappeal` | Appeal one of your own active warnings — mods accept/reject with a response |
| `=modlogs` / `/modlogs` | View a member's full moderation case history: warns, kicks, timeouts, bans (mod only) |
| `=joinpolitics` / `/joinpolitics` | Post the #politics channel application (Politics mod role required) |
| `/kickpolitics user:` | Remove the Politics role from a member (mod role or Politics Mod role required) |
| `/modvote start` | Start an anonymous timed vote on a proposal, with custom options (mod role required) |
| `/modvote close` | Manually close an open modvote early and post results (mod role required) |
| `/unserious mode: user:` | Toggle a member's access to the Serious category (mod role required) |
| `=viewedits [target]` / `/viewedits [message]` | View a message's edit history — silently tracked in the background; `=viewedits` (reply or ID/link) self-deletes and posts to #message-logs, `/viewedits` replies ephemerally and also posts a copy there (mod role required) |
| `/modlockin duration:` | Self-lock-in for focus (max 2 hours) — any message you send outside the mod category gets deleted and reposted publicly under your name/avatar with a callout; the mod category itself is exempt (mod role required) |
| `/modlockinstop` | End your own mod lock-in early (mod role required) |
| `=exportall` / `/exportall` | DM yourself a CSV of every member: username, global name, server nickname, roles, join date, account age, boost date, and activity (messages in the last 7/30 days, last message, activity level). Always rescans the last 30 days of message history first, so it can take a few minutes (mod role required) |

### Utility and maintenance

| Command | Description |
| --- | --- |
| `=end` / `/end` | See how many days remain until the semester ends |
| `=test` / `/test` | Confirm that the bot is responding |
| `=help` | Show the command overview |
| `=reminder <when> <message>` / `/reminder` | Set a reminder; the bot pings you in the same channel and DMs you when it's due. `<when>` is either a duration (`30m`, `2h`, `1d 3h`, `in 2 hours`) or a date/time in Eastern Time, EST/EDT (`3pm`, `tomorrow 9am`, `10/15 6pm`, `2026-10-15 18:00`). With `=`, quote a `<when>` that has spaces: `=reminder "tomorrow 9am" submit form` |
| `=reminderview` / `/reminderview` | See your upcoming reminders (only you can see the list) |
| `=remindercancel` / `/remindercancel` | Pick one of your upcoming reminders from a dropdown to cancel it |
| `=leavepolitics` / `/leavepolitics` | Leave the Politics role/channel (re-apply needed to rejoin) |
| `=embed <name>` / `/embed` | Post a saved embed (`rules`, `reg`, `housing`, `2031faq`, `modhandbook`), or write a custom one; `=embed` alone lists them (owner only) |
| `=sync` | Sync slash commands to the current server (owner only) |
| `=cog load` / `=cog reload` / `=cog unload` / `=cog list` | Manage cogs during development or maintenance (owner only) |
| `=postappealbutton` | Post the ban-appeal button in the appeals server (run once, owner only) |

## Permissions and notes

- Positivity Tuesday and the starboard require Manage Server permissions.
- Warning commands require moderation access that fits your server’s workflow.
- Owner-only maintenance commands are available for bot upkeep and debugging.
- The bot stores small pieces of state in `terrierbot.shelve` and reads the token from `token.txt` or `DISCORD_TOKEN` when it starts.
- The birthday role is assigned and removed automatically once a day, based on the current date in America/New_York — `/birthday export` and `/birthday override` require the mod role.
- Dining data is scraped from bu.edu/dining and cached in memory (30 min for hall pages/menus, 15 min for Open Now). A background task refreshes Open Now and the hall pages every 15 minutes, expired copies (up to 6h old) are served instantly while a refresh runs in the background, and if bu.edu is down the bot keeps serving the last good copy marked "(stale)". To tune which condiments/toppings the compact menu hides, edit `EXTRAS_RE` in `cogs/campus/diningCog.py`; `/diningopen` display names live in `SHORT_NAMES` there. Marciano, Warren and West use their date-specific posted hours; other locations use the Open Now page's typical hours. Fenway's menu is on Sodexo's site, which disallows automated access, so `/dining fenway` only links to it. Tests: `python -m pytest tests/test_dining.py`.
- Class chat detection has no command — it watches messages for BU class codes, points to that class's thread in the class-chats forum channel if one exists, and auto-creates one (with a tag, when a matching one exists) once a code is mentioned 3+ times in 30 days. Reminders for the same code/channel are throttled to once per 24h.

## Troubleshooting

- If the bot does not start, confirm that your token is present and that the file is readable.
- If slash commands do not appear after a restart, run `=sync` while the bot is connected to the server.
- If a feature does not work as expected, verify that the bot has the required permissions in the relevant channel or server.
- If you are developing or reloading cogs, use the owner-only cog commands to test changes without restarting the whole bot.

## Project layout

```text
TerrierBot/
├── bot.py               # Main entry point and help command
├── *.py                 # Individual cog modules for commands and features
├── requirements.txt     # Python dependencies
├── token.txt            # Discord bot token (not committed)
└── terrierbot.shelve    # Small on-disk state store for bot settings
```

