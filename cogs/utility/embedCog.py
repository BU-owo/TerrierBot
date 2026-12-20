import json as _json

import discord
from discord import app_commands
from discord.ext import commands

from bot import Context, TerrierBot
from cogs.logging.logConfig import LogChannels, MOD_ROLE_ID, resolve_user

_SERVER_OWNER_ID = 1274047585098793034


async def setup(bot: TerrierBot):
    await bot.add_cog(EmbedCog(bot))


def _build_embedreg_sequence() -> list[discord.Embed]:
    embed1 = discord.Embed(
        color=discord.Color(0x5865F2),
        title="Incoming Student Course Registration is SOON (June 9th and June 11th @ 9am EST)",
        description=(
            "My little gumdrops,\n\n"
            "Welcome to BU! I know that communication before getting to campus can be spotty and confusing, but I am here to help! "
            "You can share this post with other gumdrops you know too!\n\n"
            "If you are not aware, registration for your fall 2026 courses begins on June 9th at 9am EST for **transfers** and June 11th "
            "at 9am EST for **first-years** (if you're in a different time zone, note the difference!). Registration will remain open "
            "through the beginning of September, so you can switch your classes, add classes, drop classes, etc with 0 consequences and "
            "0 visibility on your transcript up through the beginning of the school year!\n\n"
            "It is HIGHLY recommended that you register as soon as you are able in order to grab the classes/times you want, but course "
            "registration is very flexible!\n\n"
            "View your registration time in your timezone:\n"
            "Transfer Students: <t:1781010000:t>\n"
            "First-Year Students: <t:1781182800:t>"
        ),
    )

    embed2 = discord.Embed(
        color=discord.Color(0x8B6BE8),
        title="✅ Your Tasks for RIGHT NOW! — Part 1: Figure out what classes to take!",
    )
    embed2.add_field(
        name="College Guides",
        value=(
            "Most programs have guides online to help you make decisions.\n"
            "[CAS/Pardee](https://sites.bu.edu/casreg/registration-guide-by-major/) • [Questrom](https://questromworld.bu.edu/orientation/) "
            "• [Sargent](https://bu.edu/sargent/admissions/undergraduate/admitted/sargent-college-orientation/) "
            "• [ENG](https://bu.edu/eng/academics/resources/undergraduate-student-resources/checklist-for-incoming-bu-eng-students/registration-for-incoming-eng-freshmen/) "
            "• [CDS](https://bu.edu/cds-faculty/programs-admissions/undergraduate/registration-guide-for-the-data-science-major%E2%80%AF/) "
            "• [CFA](https://bu.edu/cfa/students/incoming-undergraduate-resources/) "
            "• [COM](https://bu.edu/com/for-current-students/undergraduate-advising/registration/) "
            "• [Wheelock](https://bu.edu/wheelock/resources/students/undergraduate-students/program-plans/) "
            "• [KHC](https://bu.edu/khc/admissions/welcome-class-of/)\n"
            "Some are more helpful than others..."
        ),
        inline=False,
    )
    embed2.add_field(
        name="The Bulletin",
        value="This is called [the bulletin](https://www.bu.edu/academics/bulletin/). It is your best friend. It is the official and most up to date place to see your degree requirements.",
        inline=False,
    )
    embed2.add_field(
        name="AP / IB Scores",
        value=(
            "If you are waiting on AP or IB scores, it is recommended that you guess your score and register accordingly. "
            "If you didn't get the score you expected, you can change your classes!\n"
            "[AP credit chart](https://www.bu.edu/admissions/files/2018/06/Advanced-Credit-Guide.pdf) • "
            "[IB credit chart](https://www.bu.edu/admissions/files/2018/05/ib_course_equivalence.pdf)"
        ),
        inline=False,
    )
    embed2.add_field(
        name="First-Year Writing",
        value=(
            "First-year writing has special restrictions if you submitted a TOEFL or alternative English language exam. "
            "[Read here](https://www.bu.edu/writingprogram/curriculum/placement/)\n"
            "[WR120 Topics for Everyone](https://www.bu.edu/writingprogram/curriculum/schedule/)"
        ),
        inline=False,
    )
    embed2.add_field(
        name="Wtf is the HUB?",
        value=(
            "The HUB is BU's gen ed system. Instead of saying you need to take this math, this english, and this science, the HUB allows "
            "more flexibility by assigning HUB requirements to nearly every class at BU.\n"
            "[See what classes give what](https://www.bu.edu/hub/hub-courses/)\n"
            "There are 26 requirements that you need to fill. HOWEVER! Since every class you take has between 0-3 HUB requirements, "
            "you will get most of them done via your major classes. I would say that something like 6-8 courses outside of your major "
            "will get it all done.\n"
            "Note: The transfer HUB is different and shorter.\n"
            "[Read more here](https://www.bu.edu/hub/hub-requirements/hub-requirements-for-entering-first-year-students/)"
        ),
        inline=False,
    )
    embed2.add_field(
        name="Course Load",
        value="A typical course load is 16 credits, or four 4-credit classes. However you can take up to 18 credits for free! I don't recommend taking under 16 your first semester.",
        inline=False,
    )
    embed2.add_field(
        name="Other Notes",
        value=(
            "Your schedule will be unique to your background, interests, and experiences! There is no 1 prescribed way to pick your classes!\n"
            "There are also advisors that can help, but they have a huge stack of students reaching out to them with questions so expect a delay.\n"
            "Can't figure it out? DM me your major and any AP/IB credits you expect and I can give you a suggestion! "
            "I respond faster and more accurately lol"
        ),
        inline=False,
    )

    embed3 = discord.Embed(
        color=discord.Color(0xC46ED4),
        title="✅ Your Tasks for RIGHT NOW! — Part 2: Pick your times and professors + Register!",
    )
    embed3.add_field(
        name="1. Check for Holds",
        value=(
            "MAKE SURE you have met all the requirements to register. If you have a \"Hold\" on your account, you won't be able to register.\n"
            "[These are the requirements](https://www.bu.edu/reg/registration/requirements/)\n"
            "Incoming students have a grace period, so you don't need to do your immunizations or alcohol training before registering. "
            "MyBU will tell you very clearly if you have a hold."
        ),
        inline=False,
    )
    embed3.add_field(
        name="2. Learn how to use MyBU",
        value=(
            "[Log in to MyBU](https://student.bu.edu/MyBU/)\n"
            "CAS has a pretty decent [step by step guide](https://sites.bu.edu/casreg/registration-instructions/) on how to add classes "
            "to your Schedule Builder. This is where you will mess around with different schedules.\n"
            "Once you've decided on your favorite schedule, add it to your Shopping Cart. From here, you can register automatically once 9am EST hits!"
        ),
        inline=False,
    )
    embed3.add_field(
        name="3. How to pick classes",
        value=(
            "Read [Rate My Professors](https://www.ratemyprofessors.com/) reviews from past students\n"
            "Don't do an 8am if you can't wake up at 8AM\n"
            "Many classes require you to register for a lab and/or a discussion in addition to the lecture. Make sure you register for all "
            "of the components needed!\n"
            "Some classes may be \"Restricted\" to a certain group, meaning you can't register for it. Contact the department if you really want that class.\n"
            "You can get from one end of campus to the other in 15 minutes. It is fine to put classes one after another (but too many in a row might be overwhelming!)"
        ),
        inline=False,
    )
    embed3.add_field(
        name="4. Register!",
        value=(
            "Set an alarm for 9am EST!\n"
            "Log in to MyBU, use your Schedule Builder and Shopping Cart to officially enroll!\n"
            "Courses in your schedule builder or shopping cart are not official until you click enroll!\n"
            "Go into registration with a few backups planned, and remember that nothing about registration is final or permanent!"
        ),
        inline=False,
    )
    embed3.add_field(
        name="Full classes?",
        value=(
            "If your preferred class is full, you can add yourself to a waitlist— definitely do this!\n"
            "If a required class is full, email your advisor— they might be able to squeeze you in!"
        ),
        inline=False,
    )

    embed4 = discord.Embed(
        color=discord.Color(0xF47EB0),
        title="*** Tips from me! ***",
        description=(
            "**You are undecided.** I do not care if you have wanted to be a doctor since you were 4, you are in a new environment and it is "
            "THE BEST time for you to dig deep and learn about yourself and your true passions. You are not stuck in your major/school, and "
            "70% of students will change their major AT LEAST once. I highly highly highly recommend using your electives/choice classes to "
            "explore topics that you have always found interesting. Now is the best time to do that! You might even decide to pursue a minor "
            "in that topic!\n\n"
            "**Flexibility is key.** It is tempting to try to optimize your schedule and refine your path to the quickest possible way. "
            "However, things will not go your way. It might not be this registration that goes awry, but your path will have plenty of bumps "
            "and you will need to pivot and re-assess where you are. This is FINE! Don't panic!\n\n"
            "**You are not forced to register within your major, or follow your advisor's guidance.** Be reasonable... But if you know you're "
            "gonna be a math major but you're in journalism right now, take the math classes! You are responsible for your own education, "
            "which is fantastic but also dangerous.\n\n"
            "**Build Community!** Taking classes with students in your major is a great way to make connections and find study buddies! Talk "
            "to the people sitting near you in class— I promise they want to get your contact info to ask for help on homeworks or meet up to "
            "study. Also, taking classes across different schools/departments can help you meet non-majors and break out of your bubble!\n\n"
            "**FY101** is a cool 1-credit option that is designed for the primary purpose of giving you built in friends and a range of "
            "connections/resources. Highly recommend!\n\n"
            "**Shop.** During the first few weeks of classes, you can drop classes, add classes, go to random lectures to see what they are "
            "like, and explore options. If the professor is a mess or the class is not for you, there is 0 shame in dropping and swapping. "
            "You won't be offending the professor, and it can be a very strategic/smart choice.\n\n"
            "If anyone has any questions, please feel free to message me or other members of the server with are in your major for feedback!"
            "This is exciting! Don't stress out over this, and know that you can't \"mess up\" at registration. There is nothing you and your "
            "advisor can't fix!\n\n"
            "Good luck jellybeans! ❤️\n\n"
            "— OwO"
        ),
    )

    return [embed1, embed2, embed3, embed4]


def _build_embedhousing_sequence() -> list[discord.Embed]:
    embed1 = discord.Embed(
        color=discord.Color(0x93E5C8),
        title="🏠 Housing FAQ",
        description=(
            "Got housing questions? Here's everything you need to know "
        ),
    )

    embed2 = discord.Embed(
        color=discord.Color(0x81BCB9),
        title="🏠 Housing FAQ — Part 1: The Basics",
    )
    embed2.add_field(
        name="Wait I hate my housing, how do I change it?",
        value=(
            "You really can't, but here's what you can try:\n"
            "1. Email housing and ask nicely\n"
            "2. Find someone to direct swap with\n"
            "3. Deal with it"
        ),
        inline=False,
    )
    embed2.add_field(
        name="Is [insert building name] really that bad?",
        value=(
            "All buildings have their pros/cons, but nothing at BU is absolutely terrible. "
            "Maybe you're used to more luxury, but living in even the freshmen dorms is a great "
            "experience! You'll meet lots of new people and learn about who you are as you adapt "
            "to being away from home. So no, it's not that bad."
        ),
        inline=False,
    )
    embed2.add_field(
        name="What is my dorm assignment like?",
        value="[Read more here](https://sites.google.com/view/directswapconnections/housing-options)",
        inline=False,
    )
    embed2.add_field(
        name="How do I find my roommate's email?",
        value=(
            "You should have their name. With their name, start by looking on the "
            "[BU directory](https://www.bu.edu/directory). If you can't find them there, "
            "search for their Instagram, LinkedIn, or Facebook. Usually there are traces "
            "of people online!"
        ),
        inline=False,
    )
    embed2.add_field(
        name="What do I pack?",
        value=(
            "Here's the packing list. Consider buying things once you get to campus!\n"
            "- [BU's official packing guide](https://www.bu.edu/housing/living/what-to-bring/)\n"
            "- [Packing checklist (Google Sheet)](https://docs.google.com/spreadsheets/d/1wycbvhXoJmffzKJz5RxjdVc4HeLxWd_nIOt_sPYVS0E/edit?usp=drive_link)\n"
            "- [Parents' packing list](https://www.bu.edu/parentsprogram/resources/college-packing-list/)"
        ),
        inline=False,
    )

    embed3 = discord.Embed(
        color=discord.Color(0x6F92AA),
        title="🏠 Housing FAQ — Part 2: Logistics & Living",
    )
    embed3.add_field(
        name="Fenway/West/Danielsen is SOOOOOO FAR from my classes!!!! What do I do?",
        value="There are shuttles, and walking is great for your physical and mental wellbeing! None of it is really that far!",
        inline=False,
    )
    embed3.add_field(
        name="How do I survive in the summer without AC?",
        value=(
            "Fans. Many fans. Keep the curtains closed in the day to keep the heat out. "
            "Know that you'll be complaining about the cold in 2 weeks...."
        ),
        inline=False,
    )
    embed3.add_field(
        name="How do I make friends?",
        value=(
            "Everyone on your floor is in the same boat as you! They're in a new environment "
            "surrounded by strangers and they desperately want to find people to connect with! "
            "I recommend putting your social media/phone on your door so people can add you, "
            "and whenever you see someone, introduce yourself. If you want to walk around campus "
            "or get lunch, grab someone from your floor by knocking on doors or wandering around "
            "until you find someone, and bring them with you. KEEP YOUR DOOR OPEN WHEN YOU ARE IN! "
            "I promise everyone else is scared and insecure about making friends (just like you!)"
        ),
        inline=False,
    )
    embed3.add_field(
        name="What if I don't like my roommate???",
        value=(
            "Guess what, no one expects you to be lifelong BFFs with your freshman year roomie! "
            "You can coexist and that is a perfectly normal and valid way to live together! If "
            "there is hostility or conflict, start by openly communicating! Agree on rules and "
            "courtesies you'll both practice... not everyone has the same expectations or cultural "
            "standards for living together, and you might need to compromise a bit. If "
            "communicating doesn't work, have an honest conversation with your RA, who can serve "
            "as a mediator to help you guys out! This is normal!"
        ),
        inline=False,
    )

    embed4 = discord.Embed(
        color=discord.Color(0x5D689B),
        title="🏠 Housing FAQ — Part 3: Stuff & Rules",
    )
    embed4.add_field(
        name="Do I need to bring a fridge or microwave?",
        value=(
            "BU offers microfridge rentals. If you have a roommate, communicate with them so you "
            "don't both get them! You're allowed to bring your own mini fridge, however, "
            "microwaves (that are NOT part of the microfridge) are not allowed."
        ),
        inline=False,
    )
    embed4.add_field(
        name="Can I bring my pet!!!!!",
        value="Girl. No.",
        inline=False,
    )
    embed4.add_field(
        name="Who's going to stop me from bringing beer, my pet hamster, and a microwave?",
        value=(
            "Actually, BU has the right to enter your space for any reason at any time! They "
            "have the right to open the drawers of the BU furniture (i.e. the dresser). However, "
            "they cannot open your personal belongings, such as a suitcase or storage unit you "
            "bring. Please don't be an idiot."
        ),
        inline=False,
    )
    embed4.add_field(
        name="Can I order Amazon to my dorm?",
        value="Yes! Your shipping address is in your housing portal.",
        inline=False,
    )
    embed4.add_field(
        name="Wait, housing came out?",
        value="Yes, for some people. Be patient if you haven't received it!",
        inline=False,
    )

    embed5 = discord.Embed(
        color=discord.Color(0x4B3F8C),
        title="🚿 I'm scared of the communal bathrooms!",
        description="That's completely normal! It just takes some getting used to. Here are some tips:",
    )
    embed5.add_field(
        name="Showers (cs majors please disregard)",
        value=(
            "• Always wear shower shoes, such as flip-flops or slides\n"
            "• Indicate you're in the shower by hanging your shower caddy on the door/wall or "
            "placing it inside the shower or right outside your door\n"
            "• You can hang your robe/towel on the hook outside your door! Consider getting a "
            "robe to walk back to your dorm room!"
        ),
        inline=False,
    )
    embed5.add_field(
        name="Toilets & Sinks",
        value=(
            "• Some people are bad at cleaning up after themselves, so please don't add to the issue\n"
            "• Please don't dump things down the sink: it can clog, plus there's remnants of food, etc.\n"
            "• Wash your hands!"
        ),
        inline=False,
    )
    embed5.add_field(
        name="General",
        value=(
            "Do you care when you see someone brushing their teeth or shaving at a sink? No? "
            "Then why do you think anyone else cares about you. Everyone has to do their business "
            "in there, and caring about others is way too much effort."
        ),
        inline=False,
    )

    return [embed1, embed2, embed3, embed4, embed5]


def _build_embedhousingrank_sequence() -> list[discord.Embed]:
    embed = discord.Embed(
        color=discord.Color(0x81BCB9),
        title="🏠 Housing Ranking Suggestions",
        description=(
            "Not sure how to rank your housing choices? Find what matters most to you "
            "below. Each list goes from **best to worst** for that priority."
        ),
    )
    embed.add_field(
        name="🤝 I prioritize COMMUNITY",
        value=(
            "1. **Warren** or **West** *(pick by location)*\n"
            "2. **Fenway**\n"
            "3. **The Towers**\n"
            "4. **KHC**\n"
            "5. **Bay State Brownstones**\n"
            "6. **HoJo** *(aka 575)*"
        ),
        inline=True,
    )
    embed.add_field(
        name="🚿 I prioritize a PRIVATE BATHROOM",
        value=(
            "1. **HoJo** — shared with roommates\n"
            "2. **KHC** — shared with suitemates\n"
            "3. **Warren** — shared with floormates\n"
            "4. **Bay State** — shared with floormates\n"
            "5. **Fenway** — 50/50 chance\n"
            "6. **The Towers** — ❌ no\n"
            "7. **West** — ❌ no"
        ),
        inline=True,
    )
    # Zero-width spacer so the two rows of inline fields line up as a 2x2 grid.
    embed.add_field(name="​", value="​", inline=False)
    embed.add_field(
        name="🛏️ I prioritize a DOUBLE ROOM",
        value=(
            "1. **The Towers** — all doubles\n"
            "2. **Warren** — nearly all doubles\n"
            "3. **West** — mostly doubles\n"
            "4. **Fenway** — doubles & some triples\n"
            "5. **KHC** — doubles & triples\n"
            "6. **Bay State** — doubles & triples\n"
            "7. **HoJo** — triples"
        ),
        inline=True,
    )
    embed.add_field(
        name="📍 I prioritize LOCATION",
        value=(
            "1. **Warren**\n"
            "2. **The Towers**\n"
            "3. **HoJo**\n"
            "4. **Bay State**\n"
            "5. **KHC**\n"
            "6. **West**\n"
            "7. **Fenway**"
        ),
        inline=True,
    )
    embed.set_footer(text="These are community suggestions. Your experience may vary!")
    return [embed]


def _build_embed2031faq_sequence() -> list[discord.Embed]:
    embed1 = discord.Embed(
        color=discord.Color(0xFFC15E),
        title="🎉 JUST ADMITTED FAQs!",
        description=(
            "Welcome to BU! Please know that as other deadlines grow closer, I will release "
            "topic-based FAQs/guides for you, but this is probably what is most urgently on your mind!"
        ),
    )

    embed2 = discord.Embed(
        color=discord.Color(0xFF8C42),
        title="📅 Timeline",
        description=(
            "The last day to commit to BU is **May 1st**. All the important (and time sensitive) "
            "deadlines are not until **AFTER** that!"
        ),
    )
    embed2.add_field(
        name="🏠 Housing",
        value=(
            "• **Application Opens:** April (it is NOT first-come, first-serve... no rush!)\n"
            "• **Application Closes:** May\n"
            "• **Housing Assignments Released:** June"
        ),
        inline=False,
    )
    embed2.add_field(
        name="💸 Tuition",
        value=(
            "• **Deposit Due:** January (ED1), February (ED2), May 1st (RD)\n"
            "• **Tuition Payment:** Early August\n"
            "• Sign up for a payment plan in **MAY** to avoid a large lump sum payment"
        ),
        inline=False,
    )
    embed2.add_field(
        name="📚 School",
        value=(
            "• **Course Registration:** Mid-June\n"
            "• **First Day of School!!!!** September 2nd, 2027"
        ),
        inline=False,
    )

    embed3 = discord.Embed(
        color=discord.Color(0xF25C7A),
        title="❓ FAQs",
    )
    embed3.add_field(
        name="Can I change my major?",
        value=(
            "Yes! Sometimes you can reach out to admissions after being accepted and ask for an "
            "official change, but if not, it is really easy to register for your intended major "
            "and do the official switch later."
        ),
        inline=False,
    )
    embed3.add_field(
        name="Is there grade deflation?",
        value=(
            "Sigh… Largely a myth. BU grades fairly, and the average grade in most classes is a "
            "B to B+. Other schools have rampant inflation, where 70% of grades given are an A. "
            "At BU, A's mean something, and med schools, law schools, and employers know that some "
            "schools artificially inflate their students' grades. At BU, you get the grade you "
            "earn. No handouts!\n"
            "-# Note: There are OF COURSE a few exceptions and problematic classes!"
        ),
        inline=False,
    )
    embed3.add_field(
        name="What is CGS?",
        value=(
            "CGS is the College of General Studies. You start in January and study in CGS for "
            "two years, completing nearly all of your HUB requirements before you switch to any "
            "school at BU for your final two years. You get the same exact degree, just a "
            "different path. Usually, students admitted to CGS had a non-traditional path, or had "
            "a weak point in their application which made it so BU couldn't admit through the "
            "typical route, but BU really wanted that student at the university, so they put them "
            "in CGS. You are not bound via the ED decision if you do not get into your first "
            "choice school. You cannot transfer out of CGS early or appeal the decision."
        ),
        inline=False,
    )
    embed3.add_field(
        name="I can't afford BU! What do I do?",
        value=(
            "Appeal your aid. It is worth attempting, even if you only get a bit extra! "
            "If you still can't afford it, consider other options."
        ),
        inline=False,
    )
    embed3.add_field(
        name="Will my aid be decreased?",
        value=(
            "BU guarantees your aid for your 4 years. It will increase by percentage with tuition "
            "increases. No, your aid will NOT decrease if you become a millionaire."
        ),
        inline=False,
    )

    embed4 = discord.Embed(
        color=discord.Color(0x8E4FA3),
        title="🧠 What You Should Be Thinking About",
        description=(
            "1. Make sure your high school grades don't slip!\n"
            "2. If you have a disability, start collecting documentation from your doctor, because "
            "Disability and Access Services (DAS) is known to be slow...\n"
            "3. You can choose a roommate OR go random. Chat in the Discord to find one!"
        ),
    )

    return [embed1, embed2, embed3, embed4]


def _build_embedmodhandbook_sequence(server_owner_display: str) -> list[discord.Embed]:
    MOD_IMPORTANT_CHANNEL = 1401924438341062798
    MOD_FEET_CHANNEL = 1446304077213597807
    OWO_DOOMER_CHANNEL = LogChannels.DOOMER
    CONFESSION_REVIEW_CHANNEL = 1441905934975635566
    FRIENDLY_CHECK_IN_CHANNEL = 1498345257455194242
    MOD_QUEUE_CHANNEL = LogChannels.QUEUE
    MOD_ROLE = MOD_ROLE_ID

    # Regex patterns that trigger an automatic warning (raw strings so \b, \s etc. stay literal)
    AUTOWARN_PATTERNS = [
        r"\bch[i1]nk",
        r"ch[i1]ng[\s\-_]*ch[o0]ng",
        r"n[i1]gg[e3a]",
        r"n[e3]gr[oaie]",
        r"\bn[i1]gg?s?\b",
        r"\bsp[i1]ck?s?\b",
    ]

    embed1 = discord.Embed(
        title="🛡️ Terrier Hub Moderator Handbook",
        description=(
            "Terrier Hub exists to create a welcoming space for the entire BU community to find "
            "connection, seek support, and have fun.\n\n"
            "**As moderators, we:**\n"
            "• Enforce the rules fairly\n"
            "• Lead by example\n"
            "• Protect the community and its members\n"
            "• Stay approachable, respectful, and impartial\n"
            "• Communicate with the mod team\n"
            "• Always ask for help when unsure"
        ),
    )
    embed1.add_field(
        name="Contents",
        value=(
            "1️⃣ Responsibilities & Moderation Approach\n"
            "2️⃣ Punishments\n"
            "3️⃣ The Rules\n"
            "4️⃣ Policies & Moderator Tools\n"
            "5️⃣ Communication, Voting & Appeals\n"
            "6️⃣ Term Length & Mod Channels"
        ),
        inline=False,
    )
    embed1.set_footer(text="Last updated: August 2026")

    embed2 = discord.Embed(
        title="✅ Responsibilities & Moderation Approach",
    )
    embed2.add_field(
        name="Responsibilities",
        value=(
            "• Assassinate scammers, bots, and spam quickly\n"
            "• Keep conversations civil\n"
            "• Respond to reports and pings\n"
            "• Communicate ideas and concerns to the team\n"
            "• Punish when rules are violated\n"
            "• Help defuse conflicts before they escalate\n"
            "• Foster a welcoming environment\n"
            "• Suggest ideas to improve and grow the server"
        ),
        inline=False,
    )
    embed2.add_field(
        name="Moderation Approach",
        value=(
            "We strive for fair, impartial, and merciful moderation.\n"
            "• Assume good faith until proven otherwise\n"
            "• Educate before punishing whenever possible\n"
            "• Be consistent and unbiased\n"
            "• Recognize your own biases\n"
            "• Stay aware of your emotional state — step away and let someone else handle it if needed\n"
            "• When in doubt, ask another moderator\n"
            "• Take the least severe action to resolve a situation"
        ),
        inline=False,
    )
    embed2.add_field(
        name="Engaging Without Bias",
        value=(
            "Mods need to be able to engage with everyone without prejudice or bias, despite any "
            "previously held qualms or experiences. You may choose to step back if there is another "
            "mod already engaged, however if there is no other mod available or otherwise currently "
            "engaged, you must step in — if you don't see another mod typing, you should start typing."
        ),
        inline=False,
    )

    embed3 = discord.Embed(
        title="⚖️ Punishments",
    )
    embed3.add_field(
        name="For Community Members",
        value=(
            "**Verbal Warning**\n"
            "> **When:** Minor first offenses or accidental issues\n"
            "> **Vote:** None\n"
            "> **Method:** Publicly or in a ticket\n\n"

            "**Delete Message**\n"
            "> **When:** Harmful, inappropriate, or rule-breaking content\n"
            "> **Vote:** None\n"
            "> **Method:** Delete the message\n\n"

            "**Time Out**\n"
            "> **When:** User won't disengage or needs to cool off\n"
            "> **Vote:** None\n"
            "> **Method:** TerrierBot `=timeout` / `/timeout`\n\n"

            "**Warning**\n"
            "> **When:** Clear rule violations or repeated behavior\n"
            "> **Vote:** None\n"
            "> **Method:** TerrierBot `=warn` / `/warn`\n\n"

            "**Ban**\n"
            "> **When:** Severe violations or excessive warnings\n"
            "> **Vote:** Required if under 5 active warnings; 5+ active warnings, any mod can ban unilaterally\n"
            "> **Method:** TerrierBot `/ban`"
        ),
        inline=False,
    )
    embed3.add_field(
        name="For Bots",
        value=(
            "TerrierBot `/ban` - no vote or warning count needed \n"
            "If unsure whether an account is a bot, use TerrierBot `/hardmute` and ask about their "
            "affiliation in <#1498345257455194242>. `/unmute` reverses it once things are sorted out.\n"
            "When in doubt, time out."
        ),
        inline=False,
    )
    embed3.add_field(
        name="Warnings as a Log",
        value=(
            "A warning isn't a strike "
            "toward an automatic ban, it's a log entry. It builds the paper trail (`=modlogs`) that "
            "helps the next mod make an informed call.\n"
            "Warnings don't expire — they stay active until removed by a mod (`=warnremove`) or "
            "a successful `/warnappeal`."
        ),
        inline=False,
    )

    # NEW: banning bots checklist
    embed8 = discord.Embed(
        title="🤖 Banning Bots",
        description=(
            "Banning bots fast is very important, but there are a few things to confirm before you do so:"
        ),
    )
    embed8.add_field(
        name="Confirm first",
        value=(
            "1. Do their roles and posts match up? ie. class of '13 high schooler, undergrad in SPH, etc\n"
            "2. Do they have a post history (does it match)?\n"
            "3. If they are in the student hub, they are a BU student\n"
            "4. Is the scam familiar (macbook, camera, PS5, \"im moving out\") or new?"
        ),
        inline=False,
    )
    embed8.add_field(
        name="If anything gives you pause",
        value=(
            "`=hardmute <member>`. Hard muting completely removes them from the rest of the server and "
            f"once they are there in <#{FRIENDLY_CHECK_IN_CHANNEL}>, there is no rush."
        ),
        inline=False,
    )

    embed4 = discord.Embed(
        title="📜 The Rules",
        description=(
            "1. No harassment or insults.\n"
            "2. No bigotry, hate speech, hate symbols, or use of slurs.\n"
            "3. Don't be edgy, provocative, or baiting in a way that upsets people or starts "
            "needless arguments.\n"
            "4. No spamming chat or misusing pings.\n"
            "5. No doxxing identities or personal information, including sharing DMs without "
            "permission.\n"
            "6. No threats of harm or encouraging any behaviors that endanger health/safety.\n"
            "7. No NSFW (sexual/flirting) or NSFL (gore/violent) content or language.\n"
            "8. No scams allowed. Self-promotion requires prior approval.\n"
            "9. Mods reserve the right to interpret, enforce, and change rules to keep the "
            "community healthy.\n\n"
            "Always follow [Discord Community Guidelines](https://discord.com/guidelines)."
        ),
    )
    embed4.add_field(
        name="📚 Academic Integrity Policy",
        value=(
            "We have a ZERO TOLERANCE policy for anything that infringes against the policies set "
            "by the university or individual professors. Any academic misconduct will result in a ban."
        ),
        inline=False,
    )

    # NEW: slurs
    embed9 = discord.Embed(
        title="🚫 Slurs",
        description="We are using discord's \"Insults & Slurs\" filter.",
    )
    embed9.add_field(
        name="These words are allowed despite being in the filter",
        value=(
            "`asshat, asshole, cuck, cuckold, cum, cunt, dumbfuck, fucker, fuckhead, gaylord, "
            "kill yourself, kys, motherfucker, motherfucking, shitbag, shithead, slut, "
            "suck my dick, wanker, whore`"
        ),
        inline=False,
    )
    embed9.add_field(
        name="These words are NOT allowed despite NOT being in the filter",
        value=(
            "`beaner, chinaman, currymuncher, goy, goyim, gypped, gypsy, kike, kikes, ladyboys, "
            "pajeet, queef, queefed, queefing, queefs, schizo, schizos, straggot, trannies, "
            "tranny, zio, zios`"
        ),
        inline=False,
    )
    embed9.add_field(
        name="These words result in an automatic warning",
        value="```\n" + "\n".join(AUTOWARN_PATTERNS) + "\n```",
        inline=False,
    )

    # NEW: NSFW examples
    embed10 = discord.Embed(
        title="🔞 NSFW Examples",
        description=(
            "\"I'm gonna bang your mom\" → No warn\n"
            "\"I'm gonna shove my cock into your mom's pussy\" → **WARN**\n"
            "\"I need to goon\" → No warn\n"
            "\"I'm gonna jack off and cum all over the place\" → **WARN**\n"
            "\"Can I finger you?\" → Depends: about a member = **WARN**, random throwaway = either way\n"
            "\"I'm gonna kms\" → No warn\n"
            "\"I'm gonna slit my wrists\" (TW sh) → Context-dependent warn + send resources"
        ),
    )

    embed5 = discord.Embed(
        title="📋 Policies & Moderator Tools",
    )
    embed5.add_field(
        name="Teamwork",
        value=(
            "• Don't DM moderate\n"
            "• Don't make major moderation decisions alone\n"
            "• Ask questions if you're unsure\n"
            "• Don't be afraid to make mistakes"
        ),
        inline=True,
    )
    embed5.add_field(
        name="Professionalism",
        value=(
            "• Stay respectful even if the user isn't\n"
            "• Don't argue publicly\n"
            "• Keep moderator discussions private"
        ),
        inline=True,
    )
    embed5.add_field(
        name="Server Practices",
        value=(
            f"• Encourage <@&{MOD_ROLE}> instead of pinging individuals\n"
            "• Use Floof pingroles instead of manual role pings\n"
            "• Avoid unnecessary @everyone/@here pings\n"
            f"• Check mod-queue (<#{MOD_QUEUE_CHANNEL}>) regularly for /snitch alerts and report tickets that need action"
        ),
        inline=False,
    )
    embed5.add_field(
        name="Moderator Tools",
        value=(
            "**TerrierBot** — warnings, timeouts, kicks, bans, purges, lockdowns, modvotes, hardmutes, logging, boost notes\n"
            "**Floof** — Starboard, tags, Minecraft info, ping roles"
        ),
        inline=False,
    )
    embed5.add_field(
        name="Moderation Commands",
        value=(
            "The full command reference (warn, timeout, kick, ban/unban, purge/purgeafter, "
            "lockdown/unlock, modvote, roleboost, and more) is posted separately — see the "
            "Moderation Commands doc. Refer to it for exact syntax before running an unfamiliar command."
        ),
        inline=False,
    )

    embed6 = discord.Embed(
        title="🗣️ Communication, Voting & Appeals",
    )
    embed6.add_field(
        name="Communication",
        value=(
            "• Communicate every moderation action in the mod channels\n"
            "• Explain your reasoning\n"
            "• Ask before making major decisions\n"
            "• Tell the team if you accidentally make a mistake\n"
            "• Don't silently undo another moderator's actions\n"
            "• If you disagree with another moderator, discuss it!"
        ),
        inline=False,
    )
    embed6.add_field(
        name="Voting",
        value=(
            f"Bans require a majority vote **unless** the target already has 5+ active warnings, in which case "
            f"any mod can ban unilaterally. Warnings can be issued unilaterally, no vote. Anyone can start a "
            f"vote — ping <@&{MOD_ROLE}>, state your case, and try not to make it too lengthy."
        ),
        inline=False,
    )
    embed6.add_field(
        name="Appeals",
        value=(
            f"**Bans** — the ban DM links to our dedicated appeals server; the button there opens a "
            f"modal that posts to mod-queue (<#{MOD_QUEUE_CHANNEL}>) for a mod to Approve/Deny.\n"
            f"**Warnings** — the user runs `/warnappeal`, picks the warning, and a mod Accepts/Rejects "
            f"it from mod-queue (<#{MOD_QUEUE_CHANNEL}>)."
        ),
        inline=False,
    )
    embed6.add_field(
        name="Confession Bans",
        value=(
            f"Handled automatically as confessions come through <#{CONFESSION_REVIEW_CHANNEL}> for review — "
            "no separate process needed."
        ),
        inline=False,
    )

    embed7 = discord.Embed(
        title="🎓 Term Length & Mod Channels",
    )
    embed7.add_field(
        name="Term Length",
        value=(
            "We're looking for mods to stay active in the community. If you feel unable to keep up with "
            f"your duties, reach out to the server owner ({server_owner_display}) — they'll check in periodically "
            "to see if you're interested in continuing.\n"
            "1 year post-graduation, moderators can move into a Moderator Emeritus role, where they can "
            "offer wisdom/insight but no longer vote or make decisions."
        ),
        inline=False,
    )
    embed7.add_field(
        name="Mod Channels",
        value=(
            f"<#{MOD_IMPORTANT_CHANNEL}> — main moderation decision channel\n"
            f"<#{MOD_QUEUE_CHANNEL}> — snitch alerts and report tickets, check regularly\n"
            f"<#{MOD_FEET_CHANNEL}> — moderator unserious channel\n"
            f"<#{OWO_DOOMER_CHANNEL}> — please ignore"
        ),
        inline=False,
    )

    embeds = [
        embed1, embed2, embed3, embed8, embed4,
        embed9, embed10, embed5, embed6, embed7,
    ]

    # Navy -> crimson gradient, evenly spaced across however many embeds there are
    start, end = (0x1B, 0x2A, 0x4A), (0xB2, 0x22, 0x22)
    for i, embed in enumerate(embeds):
        t = i / (len(embeds) - 1)
        embed.color = discord.Color.from_rgb(
            *(round(s + (e - s) * t) for s, e in zip(start, end))
        )

    return embeds


def _build_embedrules_sequence() -> list[discord.Embed]:
    RULES_CHANNEL = 1396542143803424768

    embed = discord.Embed(
        color=discord.Color.blurple(),
        title="Terrier Hub Rules",
        description=(
            "1. No harassment or insults.\n"
            "2. No bigotry, hate speech, hate symbols, or use of slurs.\n"
            "3. Don't be edgy, provocative, or baiting in a way that upsets people or starts "
            "needless arguments.\n"
            "4. No spamming chat or misusing pings.\n"
            "5. No doxxing identities or personal information, including sharing DMs without "
            "permission.\n"
            "6. No threats of harm or encouraging any behaviors that endanger health/safety.\n"
            "7. No NSFW (sexual/flirting) or NSFL (gore/violent) content or language.\n"
            "8. No scams allowed. Self-promotion requires prior approval.\n"
            "9. Mods reserve the right to interpret, enforce, and change rules to keep the "
            "community healthy.\n\n"
            "Always follow [Discord Community Guidelines](https://discord.com/guidelines)."
        ),
    )
    embed.add_field(
        name="📚 Academic Integrity Policy",
        value=(
            "**ZERO TOLERANCE** for anything infringing university or professor policy.\n"
            "Any academic misconduct results in a **ban**."
        ),
        inline=False,
    )
    embed.add_field(
        name="⚖️ Punishment",
        value=(
            "**Timeouts:** Mod discretion — for heated situations, spam, or disruption.\n"
            "**Warning Policy:** Any violation results in a **warning**, viewable with `/mywarns`.\n"
            "**Ban Policy:** Severe or repeated violations result in a **ban**.\n"
            "*Use `/warnappeal` to appeal a warning.*"
        ),
        inline=False,
    )
    embed.add_field(
        name="📣 Reporting",
        value=(
            "Ping **@Moderator** for help.\n"
            "`/snitch` for an immediate, silent alert.\n"
            f"Create a ticket in <#{RULES_CHANNEL}> to discuss a concern.\n"
            "Use the Anonymous Feedback Form for anonymous feedback."
        ),
        inline=False,
    )
    embed.set_footer(
        text=(
            "This is an unofficial, student-run server not affiliated with Boston University. "
            "Posts here don't reflect BU's views. Participate at your own discretion."
        )
    )

    return [embed]


class EmbedModal(discord.ui.Modal, title="Send Embed"):
    embed_title = discord.ui.TextInput(
        label="Title",
        placeholder="Embed title (optional)",
        required=False,
        max_length=256,
    )
    description = discord.ui.TextInput(
        label="Body (supports # headings, **bold**)",
        placeholder="# Big heading\n## Smaller heading\n\nRegular text, **bold**, *italic*, > quote...",
        style=discord.TextStyle.paragraph,
        required=False,
        max_length=4000,
    )
    description2 = discord.ui.TextInput(
        label="Body (cont.)",
        placeholder="Continued text here...",
        style=discord.TextStyle.paragraph,
        required=False,
        max_length=1024,
    )
    color = discord.ui.TextInput(
        label="Color (hex, e.g. #cc0000)",
        placeholder="#cc0000",
        required=False,
        max_length=10,
    )
    footer = discord.ui.TextInput(
        label="Footer",
        placeholder="Footer text (optional)",
        required=False,
        max_length=2048,
    )

    def __init__(self, target: discord.abc.Messageable):
        super().__init__()
        self.target = target

    async def on_submit(self, interaction: discord.Interaction):
        embed = discord.Embed()
        if self.embed_title.value:
            embed.title = self.embed_title.value
        if self.description.value:
            embed.description = self.description.value
        if self.color.value:
            try:
                embed.color = discord.Color(int(self.color.value.lstrip("#").lstrip("0x"), 16))
            except ValueError:
                await interaction.response.send_message("Invalid color — use hex like `#cc0000`.", ephemeral=True)
                return
        if self.description2.value:
            embed.add_field(name="\u200b", value=self.description2.value, inline=False)
        if self.footer.value:
            embed.set_footer(text=self.footer.value)
        await self.target.send(embed=embed)
        await interaction.response.send_message("Embed sent! ✅", ephemeral=True)


# Saved embed sets, posted with `/embed name:<preset>` or `=embed <preset>`.
# Key (what you type) -> label (shown in the /embed dropdown and the =embed list).
# To add one: write a _build_*_sequence function above, add it here, and add a
# branch for it in EmbedCog._preset_embeds.
EMBED_PRESETS: dict[str, str] = {
    "rules": "Server rules",
    "reg": "Course registration guide",
    "housing": "Housing FAQ",
    "housingrank": "Housing ranking suggestions",
    "2031faq": "Class of 2031 just-admitted FAQ",
    "modhandbook": "Moderator handbook",
}


def _preset_list_text() -> str:
    lines = [f"`{key}` — {label}" for key, label in EMBED_PRESETS.items()]
    return (
        "**Saved embeds:**\n" + "\n".join(lines) + "\n\n"
        "Post one with `=embed <name>` (or `=embed #channel <name>`), or `/embed name:`.\n"
        "Custom: `=embed {json}`, attach a .json file, or run `/embed` with no name."
    )


class EmbedCog(commands.Cog, name="Embed", description="Send rich embeds. Owner only."):
    def __init__(self, bot: TerrierBot):
        self.bot = bot
        print("Embed Cog Ready")

    async def _preset_embeds(self, key: str) -> list[discord.Embed]:
        if key == "rules":
            return _build_embedrules_sequence()
        if key == "reg":
            return _build_embedreg_sequence()
        if key == "housing":
            return _build_embedhousing_sequence()
        if key == "housingrank":
            return _build_embedhousingrank_sequence()
        if key == "2031faq":
            return _build_embed2031faq_sequence()
        if key == "modhandbook":
            owner = await resolve_user(self.bot, _SERVER_OWNER_ID)
            owner_display = f"<@{_SERVER_OWNER_ID}> (**{owner}**)" if owner is not None else f"<@{_SERVER_OWNER_ID}>"
            return _build_embedmodhandbook_sequence(owner_display)
        raise KeyError(key)

    @app_commands.command(name="embed", description="Post a saved embed, or write a new one. (Owner only)")
    @app_commands.describe(
        name="Saved embed to post (leave empty to write a new one)",
        channel="Channel to send to (defaults to this channel)",
    )
    @app_commands.choices(
        name=[app_commands.Choice(name=label, value=key) for key, label in EMBED_PRESETS.items()]
    )
    async def embed_slash(
        self,
        interaction: discord.Interaction,
        name: app_commands.Choice[str] | None = None,
        channel: discord.TextChannel | discord.Thread | None = None,
    ):
        if not await self.bot.is_owner(interaction.user):
            await interaction.response.send_message("That command is not for you.", ephemeral=True)
            return
        target: discord.abc.Messageable = channel or interaction.channel  # type: ignore[assignment]
        if name is None:
            await interaction.response.send_modal(EmbedModal(target))
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        for embed in await self._preset_embeds(name.value):
            await target.send(embed=embed)
        await interaction.followup.send(f"Posted **{name.name}** ✅", ephemeral=True)

    @commands.command(name="embed")
    @commands.is_owner()
    async def send_embed(
        self, ctx: Context, channel: discord.TextChannel | discord.Thread | None = None, *, json_text: str = ""
    ):
        """Post a saved embed by name, or send custom embeds from JSON. (Owner only)

        Saved:    =embed rules   /   =embed #channel housing
        List:     =embed   (or =embed list)

        Formats:
          Single:   {"title": "...", "description": "..."}
          Array:    [{"title": "Part 1"}, {"title": "Part 2"}]
          Gradient: {"gradient": ["#ff0000", "#0000ff"], "embeds": [{...}, {...}]}

        Per-embed fields: title, description, color (hex or int), footer,
        thumbnail (url), image (url), fields (list of {name, value, inline}).
        """
        if ctx.message.attachments:
            raw = await ctx.message.attachments[0].read()
            json_text = raw.decode("utf-8")

        key = json_text.strip().lower()
        if not key or key == "list":
            _ = await ctx.send(_preset_list_text())
            return

        if key in EMBED_PRESETS:
            target_channel: discord.abc.Messageable = channel or ctx.channel
            if channel is None or channel.id == ctx.channel.id:
                try:
                    await ctx.message.delete()
                except (discord.Forbidden, discord.HTTPException):
                    pass
            for embed in await self._preset_embeds(key):
                await target_channel.send(embed=embed)
            if channel is not None and channel.id != ctx.channel.id:
                await ctx.message.add_reaction("✅")
            return

        if not json_text.lstrip().startswith(("{", "[")):
            _ = await ctx.send(f"No saved embed called `{json_text.strip()}`.\n\n{_preset_list_text()}")
            return

        try:
            data = _json.loads(json_text)
        except _json.JSONDecodeError as e:
            _ = await ctx.send(f"Invalid JSON: {e}")
            return

        gradient_stops: list[tuple[int, int, int]] | None = None

        if isinstance(data, dict) and "embeds" in data:
            # Wrapper object — may have gradient
            raw_stops = data.get("gradient")
            if raw_stops and isinstance(raw_stops, list) and len(raw_stops) >= 2:
                def hex_to_rgb(h: str) -> tuple[int, int, int]:
                    v = int(str(h).lstrip("#").lstrip("0x"), 16)
                    return (v >> 16) & 0xFF, (v >> 8) & 0xFF, v & 0xFF
                gradient_stops = [hex_to_rgb(s) for s in raw_stops]
            items = data["embeds"]
            if not isinstance(items, list):
                items = [items]
        elif isinstance(data, dict):
            items = [data]
        elif isinstance(data, list):
            items = data
        else:
            _ = await ctx.send("JSON must be an object `{...}` or array `[...]`.")
            return

        def lerp_color(stops: list[tuple[int, int, int]], t: float) -> discord.Color:
            """Interpolate across multiple color stops. t in [0, 1]."""
            if len(stops) == 1:
                return discord.Color(stops[0][0] << 16 | stops[0][1] << 8 | stops[0][2])
            segment = t * (len(stops) - 1)
            lo = int(segment)
            hi = min(lo + 1, len(stops) - 1)
            local_t = segment - lo
            r = round(stops[lo][0] + (stops[hi][0] - stops[lo][0]) * local_t)
            g = round(stops[lo][1] + (stops[hi][1] - stops[lo][1]) * local_t)
            b = round(stops[lo][2] + (stops[hi][2] - stops[lo][2]) * local_t)
            return discord.Color(r << 16 | g << 8 | b)

        def build_embed(d: dict, color_override: discord.Color | None = None) -> discord.Embed:
            embed = discord.Embed()
            if title := d.get("title"):
                embed.title = str(title)
            if description := d.get("description"):
                embed.description = str(description)
            if color_override is not None:
                embed.color = color_override
            elif (color := d.get("color")) is not None:
                if isinstance(color, str):
                    color = int(color.lstrip("#").lstrip("0x"), 16)
                embed.color = discord.Color(int(color))
            if footer := d.get("footer"):
                embed.set_footer(text=str(footer))
            if thumbnail := d.get("thumbnail"):
                embed.set_thumbnail(url=str(thumbnail))
            if image := d.get("image"):
                embed.set_image(url=str(image))
            for field in d.get("fields", []):
                embed.add_field(
                    name=str(field.get("name", "") or "\u200b"),
                    value=str(field.get("value", "") or "\u200b"),
                    inline=bool(field.get("inline", False)),
                )
            return embed

        valid_items = [item for item in items if isinstance(item, dict)]
        n = len(valid_items)
        embeds: list[discord.Embed] = []
        for i, item in enumerate(valid_items):
            override = None
            if gradient_stops:
                t = i / (n - 1) if n > 1 else 0.0
                override = lerp_color(gradient_stops, t)
            embeds.append(build_embed(item, override))

        if not embeds:
            _ = await ctx.send("No valid embed objects found.")
            return

        target: discord.abc.Messageable = channel or ctx.channel
        for i in range(0, len(embeds), 10):
            await target.send(embeds=embeds[i:i+10])
        if channel is not None:
            await ctx.message.add_reaction("✅")
