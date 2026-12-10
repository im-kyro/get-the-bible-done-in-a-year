import os
import re
import asyncio
from urllib.parse import quote

import aiohttp
import discord
from aiohttp import web

TOKEN = os.environ["DISCORD_TOKEN"]
TARGET_USER_ID = int(os.environ["TARGET_USER_ID"])

TRANSLATION = os.environ.get("TRANSLATION", "web")
DAILY_TARGET = float(os.environ.get("DAILY_TARGET", "70"))
SHORT_WORDS = int(os.environ.get("SHORT_WORDS", "10"))

BOOKS = [
    ("Genesis", 50), ("Exodus", 40), ("Leviticus", 27), ("Numbers", 36),
    ("Deuteronomy", 34), ("Joshua", 24), ("Judges", 21), ("Ruth", 4),
    ("1 Samuel", 31), ("2 Samuel", 24), ("1 Kings", 22), ("2 Kings", 25),
    ("1 Chronicles", 29), ("2 Chronicles", 36), ("Ezra", 10), ("Nehemiah", 13),
    ("Esther", 10), ("Job", 42), ("Psalms", 150), ("Proverbs", 31),
    ("Ecclesiastes", 12), ("Song of Solomon", 8), ("Isaiah", 66),
    ("Jeremiah", 52), ("Lamentations", 5), ("Ezekiel", 48), ("Daniel", 12),
    ("Hosea", 14), ("Joel", 3), ("Amos", 9), ("Obadiah", 1), ("Jonah", 4),
    ("Micah", 7), ("Nahum", 3), ("Habakkuk", 3), ("Zephaniah", 3),
    ("Haggai", 2), ("Zechariah", 14), ("Malachi", 4), ("Matthew", 28),
    ("Mark", 16), ("Luke", 24), ("John", 21), ("Acts", 28), ("Romans", 16),
    ("1 Corinthians", 16), ("2 Corinthians", 13), ("Galatians", 6),
    ("Ephesians", 6), ("Philippians", 4), ("Colossians", 4),
    ("1 Thessalonians", 5), ("2 Thessalonians", 3), ("1 Timothy", 6),
    ("2 Timothy", 4), ("Titus", 3), ("Philemon", 1), ("Hebrews", 13),
    ("James", 5), ("1 Peter", 5), ("2 Peter", 3), ("1 John", 5),
    ("2 John", 1), ("3 John", 1), ("Jude", 1), ("Revelation", 22),
]

MARKER = re.compile(r"next\|(\d+)\|(\d+)\|(\d+)")
chapter_cache = {}
send_lock = asyncio.Lock()
clicked = set()
started = False


def weight(text):
    return 0.2 if len(text.split()) < SHORT_WORDS else 1.0


async def get_chapter(session, book_idx, chapter):
    key = (book_idx, chapter)
    if key in chapter_cache:
        return chapter_cache[key]
    name = BOOKS[book_idx][0]
    url = f"https://bible-api.com/{quote(f'{name} {chapter}')}?translation={TRANSLATION}"
    for attempt in range(3):
        async with session.get(url) as r:
            if r.status == 200:
                data = await r.json()
                verses = [(v["verse"], v["text"].strip().replace("\n", " ")) for v in data["verses"]]
                chapter_cache[key] = verses
                return verses
        await asyncio.sleep(2 * (attempt + 1))
    raise RuntimeError(f"couldn't fetch {name} {chapter}")


async def build_reading(book_idx, chapter, verse):
    """Collect verses until the weighted score hits the target.
    Returns (sections, next_position). sections is a list of (label, [(num, text)])."""
    score = 0.0
    sections = []
    async with aiohttp.ClientSession() as session:
        while score < DAILY_TARGET:
            if book_idx >= len(BOOKS):
                book_idx, chapter, verse = 0, 1, 1  # start over after Revelation
            verses = await get_chapter(session, book_idx, chapter)
            picked = []
            for num, text in verses:
                if num < verse:
                    continue
                picked.append((num, text))
                score += weight(text)
                if score >= DAILY_TARGET:
                    break
            if picked:
                sections.append((f"{BOOKS[book_idx][0]} {chapter}", picked))
            last = picked[-1][0] if picked else verse
            if picked and last < verses[-1][0]:
                verse = last + 1
                break
            chapter += 1
            verse = 1
            if chapter > BOOKS[book_idx][1]:
                book_idx += 1
                chapter = 1
    return sections, (book_idx, chapter, verse)


def range_label(sections):
    first_label, first_v = sections[0][0], sections[0][1][0][0]
    last_label, last_v = sections[-1][0], sections[-1][1][-1][0]
    if first_label == last_label:
        return f"{first_label}:{first_v}-{last_v}"
    return f"{first_label}:{first_v} to {last_label}:{last_v}"


def format_passage(sections):
    out = []
    for label, verses in sections:
        out.append(f"**{label}**")
        out.append(" ".join(f"**{n}** {t}" for n, t in verses))
        out.append("")
    return "\n".join(out).strip()


def chunk(text, limit=1900):
    parts, cur = [], ""
    for line in text.split("\n"):
        while len(line) > limit:
            cut = line.rfind(" ", 0, limit)
            cut = cut if cut > 0 else limit
            if cur:
                parts.append(cur)
                cur = ""
            parts.append(line[:cut])
            line = line[cut:].lstrip()
        if len(cur) + len(line) + 1 > limit:
            parts.append(cur)
            cur = line
        else:
            cur = f"{cur}\n{line}" if cur else line
    if cur:
        parts.append(cur)
    return parts


class LearnedView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Okay, I learned it", style=discord.ButtonStyle.success, custom_id="learned")
    async def learned(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != TARGET_USER_ID:
            await interaction.response.send_message("This one isn't for you.", ephemeral=True)
            return
        await interaction.response.defer()
        async with send_lock:
            if interaction.message.id in clicked:
                return
            try:
                dm = await get_dm()
                await send_reading(dm)
            except Exception as e:
                print("next reading failed:", e)
                await interaction.followup.send("Couldn't get the next one, try the button again.", ephemeral=True)
                return
            clicked.add(interaction.message.id)
            await interaction.edit_original_response(view=None)


class VerseBot(discord.Client):
    async def setup_hook(self):
        self.add_view(LearnedView())


intents = discord.Intents.default()
bot = VerseBot(intents=intents)


async def get_dm():
    user = await bot.fetch_user(TARGET_USER_ID)
    return await user.create_dm()


async def find_position(dm):
    async for m in dm.history(limit=100):
        if m.author.id == bot.user.id:
            found = MARKER.search(m.content)
            if found:
                return tuple(int(x) for x in found.groups())
    return (0, 1, 1)


async def has_pending(dm):
    """True if the last reading still has its button, meaning it hasn't been clicked yet."""
    async for m in dm.history(limit=50):
        if m.author.id == bot.user.id and MARKER.search(m.content):
            return bool(m.components)
    return False


async def send_reading(dm):
    book_idx, chapter, verse = await find_position(dm)
    sections, nxt = await build_reading(book_idx, chapter, verse)
    label = range_label(sections)
    passage = format_passage(sections)

    body = f"# Today's reading\n**{label}**\n\n{passage}"
    pieces = chunk(body)
    marker = f"-# next|{nxt[0]}|{nxt[1]}|{nxt[2]}"
    if len(pieces[-1]) + len(marker) + 2 > 2000:
        pieces.append(marker)
    else:
        pieces[-1] += f"\n\n{marker}"

    for p in pieces[:-1]:
        await dm.send(p)
    await dm.send(pieces[-1], view=LearnedView())
    print("sent", label)


async def health_server():
    async def ok(_):
        return web.Response(text="ok")
    app = web.Application()
    app.add_routes([web.get("/", ok)])
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(os.environ.get("PORT", "10000"))).start()


@bot.event
async def on_ready():
    global started
    print("logged in as", bot.user)
    if started:
        return
    started = True
    try:
        dm = await get_dm()
        if await has_pending(dm):
            print("last reading still has its button, not sending a new one")
        else:
            await send_reading(dm)
    except Exception as e:
        print("startup send failed:", e)


async def main():
    await health_server()
    async with bot:
        await bot.start(TOKEN)


asyncio.run(main())
