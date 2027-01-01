# src/main.py
# Bot entry point: Discord client setup, on_message entry/zoog parsing, editing an entry by editing its message, auto de-zooging coined words (with a 4-second random message, plus a separate, lasting "🎉 'word' is the Nth former zoog!" message at every 50th former zoog; 50% of the time a "thank you for using my suggestion" line if it was today's nudge's suggested zoog, or always "I was just thinking of that one" if the Pondering status shows it), status rotation, a celebration reply every 25 days of the word streak, the daily streak-nudge task (random minute 7:00–7:59 PM CT; each nudge ends with "How about <random zoog>?", no repeats within 10, one spelling of "a / b" lines), the 11:30 PM CT emergency reminder (🚨, suggests 3 zoogs) if there is still no word, a "💭 Pondering <zoog>" idle status, the dictionary birthday, announcing each new mini crossword (ending with "Do you think <random crossword-eligible word> will be in it?"), and DMing the owner before a GitHub token expires.
# Related files (what this file needs for certain things):
# - src/config.py: tokens, channel IDs, nudge settings, logger.
# - src/github_api.py: reading/writing files and commits on GitHub (streak, nudge state).
# - src/dictionary_manager.py: add_entry, replace_entry (edited messages), get/save_entry_message, add_to_entry and reply_additions (replies that add to a word, and editing or deleting them), add_to_zoogliography, remove_from_zoogliography (the zoog: / dezoog: commands), dezoog_coined_word (auto de-zoog after a word is coined or renamed).
# - src/dictionary_parser.py: parse_message_as_entry (turns a message into a dictionary entry).
# - src/discord_commands.py: the ! commands (!stats, !random, !streak, !help), which also import helpers from this file.
# - scripts/update_note.py: writes src/update_note.txt during each deploy (what the update was), shown as the status after a restart.
#   It watches this file's message lists by name, so if one is renamed or a new kind is added, update KINDS there.
# - Autozoog rejection: not handled in this file, so check the file that creates autozoogs.

import discord
import re
import asyncio
from discord.ext import commands
import random
from datetime import datetime, timedelta, time, timezone
from zoneinfo import ZoneInfo
import json
from pathlib import Path
from discord.ext import tasks

# Import modules from our new modular structure
from .milestones import milestone_message, streak_message
from .config import DISCORD_TOKEN, logger, NUDGE_CHANNEL_ID, NUDGE_STATE_FILE, GITHUB_OWNER, GITHUB_REPO
from .github_api import GitHubAPI
from .dictionary_manager import DictionaryManager
from .discord_commands import DictionaryCommands

# Set up the bot with a command prefix and the correct intents
intents = discord.Intents.default()
intents.messages = True
intents.guilds = True
intents.message_content = True
bot = commands.Bot(command_prefix='!', intents=intents, help_command=None)  # Disable default help

# Initialize GitHub API and dictionary manager globally
github_api = GitHubAPI()
dict_manager = DictionaryManager(github_api)

IDLE_ACTIVITIES = {
    'common': [
        ('playing', 'Wordle'),
        ('playing', 'Scrabble'),
        ('playing', 'Boggle'),
        ('watching', 'Wheel of Fortune'),
        ('watching', 'WordGirl'),
        ('watching', 'Countdown (UK)'),
        ('listening', 'The Alphabet Song'),
        ('listening', 'Word Crimes'),
        ('competing', 'the Scripps National Spelling Bee'),
        ('reading', 'The Official Scrabble Players Dictionary, Seventh Edition'),
        ('reading', "Merriam-Webster's Collegiate Dictionary (12th Edition)"),
        ('reading', 'The Merriam-Webster Dictionary'),
        ('reading', 'New Oxford American Dictionary'),
        ('reading', 'Collins English Dictionary'),
        ('reading', 'Linguistics for Dummies'),
        ('reading', 'the Unicyclist Dictionary'),
        ('reading', 'the Unicyclist Zoogliography'),
        ('playing', 'Taboo'),
        ('playing', 'Bananagrams'),
        ('playing', 'NYT Connections'),
        ('playing', 'NYT Crossword'),
        ('playing', 'NYT Mini Crossword'),
        ('playing', 'Words with Friends'),
        ('playing', 'Wordscapes'),
        ('playing', 'Scattergories'),
        ('watching', 'WordWorld'),
        ('watching', 'Password'),
        ('watching', 'La ruota della fortuna'),
        ('watching', 'The Professor and the Madman'),
        ('reading', "Merriam-Webster's Pocket Dictionary"),
        # 'text' = shown exactly as written, with no label in front
        ('playing', 'Fixy Text'),
        ('playing', 'Raconteur'),
        ('text', 'ZzZzZzZzzzzzz...'),
        ('text', 'Reviewing on Goodreads'),
        ('text', 'Visiting Half Price Books'),
        ('text', 'Eating Alphabet Soup'),
        ('text', "Comparing 'there', 'they're', and 'their'"),
        ('text', 'Mending typos'),
    ],
    'zoog': [
        ('pondering', '{zoog}'),  # one of ZOOG_STATUSES with a random zoog, filled in by build_idle_activity
    ],
    'infrequent': [
        ('text', 'Studying ancient Gilbertian dialects'),
        ('text', 'Studying Familia Romana'),
        ('text', 'Debating semantics'),
        ('text', 'Training chimps to write Shakespeare'),
        ('text', 'Placing OXYPHENBUTAZONE'),
        ('text', 'Try placing... OLEICAT?'),
        ('text', "Getting Nigel Richards' autograph"),
        ('text', 'Hanging out in the corner lounge'),
        ('text', 'Chasing a herd of zoogs'),
        ('text', 'Embarking on my second labor (zoogs)'),
        ('text', 'Every time you define a zoog, an angel gets his wings'),
        ('text', 'Claude, update the Cyclexicon. Make no mistakes.'),
        ('text', "/'junɪsaiklist dɪkʃʌneɪɹi:/"),
        ('text', 'Putting the alphabet in alphabetical order'),
        ('text', 'Words cannot be created or destroyed, only changed from one form to another.'),
        ('text', 'The word of the day is You'),
        ('text', "There's no business like word business"),
        ('text', 'While you were partying, I studied the dictionary'),
        ('text', 'Implementing mountweazels'),
        ('text', ';qlsxcncfteyrymhjlyhuuoaw!'),
        ('text', "You wouldn't download a zoog."),
        ('text', '--.. --- --- --.'),
        ('text', '... . -. -.. .. -. --. / - . .-.. . --. .-. .- .--. .... .. -.-. / -- .- .. .-..'),
        ('text', "It looks like you're writing a letter. Would you like help?"),
        ('text', 'Hello world.'),
        ('text', 'Debugging my servers'),
        ('text', 'Rewriting myself in Rust'),
        ('text', 'Isaiah 29:12'),
    ],
    'rare': [
        ('playing', 'Call of Duty: Black Ops 2'),
        ('playing', 'Clair Obscur: Expedition 33'),
        ('playing', 'The Elder Scrolls IV: Oblivion'),
        ('playing', 'Tekken 8'),
        ('watching', 'John Wick'),
        ('watching', 'Breaking Bad'),
        ('reading', 'How to Make Money Smartly and Epicly'),
        ('text', 'Attending a Toby Sullivan book signing'),
        ('text', 'We come to this place for magic ...'),
        ('text', 'Give orange me give eat orange me eat orange give me eat orange give me you'),
        ('text', 'Halt, I require milk.'),
        ('text', 'Sandwiches at a price!? Satisfactory.'),
        ('text', 'Mogging on Dictionary.com'),
        ('text', "I don't even need any of this stuff. And then we can grab something to eat."),
        ('text', '💭 Pondering the limits of my immaterial existence'),
        ('text', 'Pro tip: equip a hardcover dictionary for extra damage!'),
        ('text', 'J. C. wuz here'),
        ('text', 'How many licks does it take to get to the center of the OED?'),
        ('text', 'Making sense of colorless green ideas that sleep furiously'),
    ],
}
# Always shown on these days (month, day) in Central time, and never on any other day.
HOLIDAY_STATUSES = {
    (1, 18): 'Happy National Thesaurus Day!',
    (3, 15): 'Happy National Word Day!',
    (4, 17): 'Happy National Forbonk Day!',
    (4, 21): 'Happy Big Word Day!',
    (9, 6): 'Happy National Read a Book Day!',
    (10, 16): 'Happy National Dictionary Day!',
}
# The wordings of the 'zoog' status and their odds within that group (70% for the first, 5% for each of the others).
ZOOG_STATUSES = {
    '💭 Pondering zoog: "{zoog}"': 70,
    '💭 Wondering what "{zoog}" means': 5,
    '💭 Can anyone define "{zoog}"?': 5,
    '🙏 "{zoog}" needs a definition': 5,
    '📖 Seeking a meaning for "{zoog}"': 5,
    '✍️ Define "{zoog}" before I do': 5,
    '🕯️ Waiting for someone to define "{zoog}"': 5,
}
CATEGORY_WEIGHTS = {'common': 65, 'zoog': 10, 'infrequent': 20, 'rare': 5}

NUDGE_MESSAGES = {
    'common': [
        "The {days}-day word streak is on the line tonight! Add one! ✍️",
        "{days} days of words in a row, don't stop now! ",
        "No word yet today. 🤔 and the {days}-day streak needs one.",
        "🗣️ Define whatever new word comes to mind to keep the {days}-day streak!",
        "{days} days! {days} DAYS!! That's so many consecutive word-coining days. Add to it, add to it!",
        "{days} 📅. 🤔💭👀🧐🫵✍️📄❔🙏😊⁉️",
        "{days} days of continous wordage? I can't even count that high. Keep going!! 🙌🗣️",
    ],
    'infrequent': [
        "😰 It’s getting pretty late... I fear the cold, blank pages from a word uncoined. 🥶 Add a word now to extend the {days}-day streak!",
        "Hi, it’s the dictionary! I missed you. Coin something, please! {days} days and counting!",
        "Word word word word word word word word word word word word. Oh how I love them. Could you add one to advance the {days}-day streak.",
        "Oh I get it. You just, don't like coining words. Who needs a {days}-day streak? Well then DON'T coin a word. See if I care!!.                                                                (i didn't mean it. please... drop some hip slang or something.)",
    ],
    'rare': [
        "I sit upon an inert, dust-ridden shelf of great tomes. The great works of Homer, Shakespeare, Dostoevsky, and Sullivan surround me. These I aspire to, to enlighten the mind and uplift the human person. Yet, how can I? With pages incomplete, I wrestle with quandaries no book has dealt with since the composition books of yore. My feeble message cries out. My message in a bottle crosses the horizon. Suddenly, it seems to be heard. Green circles appear beside profile images. Glorious Unicyclists... Gilbertians, Nooptoners, the lot of you! Heed my... simple request. Oh please oh please oh please oh please add a new word! Th-The {days}-day streak!!! Ah- I- You don't wanna forget... do you?? 🥺🥺🥺 Pwetty pweese?? Oh here come the waterworks AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA oh my pages! They sog!! Oh, catch me as I faint. How dare you allow this? You just don't care I guess! Well fine. Be like that! I never wanted defintions anyway. Oh what am I saying? Get a hold of yourself Unicyclist Dictionary!! Ah now where was I... oh um, yes. Could you... coin a word? Thx. 🤙",
    ],
}
NUDGE_CATEGORY_WEIGHTS = {'common': 79, 'infrequent': 20, 'rare': 1}

# Sent for 4 seconds when a newly coined word was in the Zoogliography and got removed from it.
DEZOOG_MESSAGES = {
    'common': [
        "📖 '{word}' has been de-zooged!",
        "'{word}' is officially de-zooged. ✅",
        "One less zoog! '{word}' finally has a meaning. 📖",
        "The Zoogliography waves goodbye to '{word}'. 👋",
        "De-zoog complete: '{word}' 🧹",
    ],
    'infrequent': [
        "'{word}' graduated from the Zoogliography. 🎓",
        "'{word}' has transcended the Zoogliography. 🪽",
        "The zoog '{word}' has been defined at last. 📜",
        "'{word}' went from zoog to word. The Cyclexicon rejoiceth.",
        "'{word}' is a zoog no more. Zooglio would be proud.",
    ],
    'rare': [
        "A zoog no more. '{word}' has beed defined. 🥹",
        "🚨 ZOOG DEFINED 🚨 '{word}' has been coined!",
    ],
}
DEZOOG_CATEGORY_WEIGHTS = {'common': 79, 'infrequent': 20, 'rare': 1}

# Sent 50% of the time (instead of a normal de-zoog line) when the de-zooged word is the zoog that
# tonight's streak/dry-spell nudge suggested with "How about ___?" (same CT day only). PONDERING_THANKS is
# always sent when it's the zoog the bot's "💭 Pondering ___" idle status is showing right now.
SUGGESTION_THANKS = "📖 '{word}' has been de-zooged! Thank you for using my suggestion. 😭 I feel so validated!"
PONDERING_THANKS = "📖 '{word}' has been de-zooged! Hey, I was just thinking of that one! 💭 Great minds think alike. 🧠"
SUGGESTION_THANKS_CHANCE = 0.5
FORMER_ZOOG_MILESTONE = 50   # at 50, 100, 150... former zoogs the bot also posts "🎉 'word' is the 50th former zoog!" (not deleted)


def zoog_line_has(line: str, term: str) -> bool:
    """True if `term` is one spelling of a Zoogliography line (capitals and a "(n.)" tag don't matter)."""
    spellings = [re.sub(r"\s*\([^)]*\.\)\s*$", "", s).strip().lower() for s in line.split(" / ")]
    return term.strip().lower() in spellings


def was_todays_nudge_suggestion(term: str) -> bool:
    """True if `term` is a zoog suggested by a nudge or emergency reminder sent today (CT)."""
    state = load_nudge_state()
    recent = state.get("recent_zoogs") or []
    today = datetime.now(CENTRAL).strftime("%Y-%m-%d")
    count = 1 if state.get("last_nudge_date") == today else 0
    if state.get("last_emergency_date") == today:
        count += 3   # the emergency reminder suggests 3 zoogs
    return count > 0 and any(zoog_line_has(line, term) for line in recent[-count:])


async def announce_dezoog(channel, term: str):
    """Removes a just-coined word from the Zoogliography if it's there, and says so for 4 seconds."""
    result = dict_manager.dezoog_coined_word(term)
    shown = term if len(term) <= 50 else term[:47] + '...'
    if result:
        text = None
        if pondering_line and zoog_line_has(pondering_line, term):   # always, if the status is showing that zoog
            text = PONDERING_THANKS.format(word=shown)
        elif random.random() < SUGGESTION_THANKS_CHANCE and was_todays_nudge_suggestion(term):
            text = SUGGESTION_THANKS.format(word=shown)
        if text is None:
            category = random.choices(list(DEZOOG_CATEGORY_WEIGHTS), weights=list(DEZOOG_CATEGORY_WEIGHTS.values()), k=1)[0]
            text = random.choice(DEZOOG_MESSAGES[category]).format(word=shown)
        await channel.send(text, delete_after=4)
        count = getattr(dict_manager, "former_zoog_count", None)
        if count and count % FORMER_ZOOG_MILESTONE == 0:   # every 50th word in the Former Zoogs category: its own message, kept
            await channel.send(f"🎉 '{shown}' is the {ordinal(count)} former zoog!")
    elif result is None:
        await channel.send(f"⚠️ Couldn't de-zoog '{shown}' ({dict_manager.zoog_error or 'unknown error'}). Try `dezoog: {shown}`.", delete_after=4)

DRY_SPELL_DAYS = 10
DRY_SPELL_MESSAGES = {
    'common': [
        "Are you guys neglecting me, the poor Cyclcexicon? 😔 It's been {days} days since the last word!",
        "{days} days without a new word feels like an eternity. 🕰️",
        "It has been {days} days. It’s not too late to come back and coin a word today!",
    ],
    'infrequent': [
        "{days} days of NO new words. Where are the cycsmiths among us?! 😭🙏",
    ],
    'rare': [
        "{days} days of wordlessness!? You leave me no choice! *breathes in* ... FDAKJHFJDKASHFKJDAHFJKAHFJAKHFKJADHFJKAFHJKDAHFJKAHFKJDHFKJDHFJKDFHKJDHFJDKHFKJDHSAJFKAHJKFDHAJKFHDJAKHFJDKAHFJDKAHFJKDFHJKAHJKHJKHJKHJKHJHJKHKJHJKHJKHJKHJKHJKHKJHJKHKJHJKHJKHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHH!!!!! :AlexDead:",
    ],
}

RECENT_ZOOG_LIMIT = 10  # a suggested zoog can't come back until 10 others have been used

def pick_zoog(recent):
    """Random human-made zoog (not a predicted one), skipping the ones in `recent`.
    For "a / b" lines, one spelling is picked. Adds the line to `recent` (kept at 10).
    Returns None if the Zoogliography can't be read."""
    zoogs = dict_manager.get_zoogs()
    if not zoogs:
        return None
    fresh = [z for z in zoogs if z not in recent] or zoogs  # all used? start over
    line = random.choice(fresh)
    recent.append(line)
    del recent[:-RECENT_ZOOG_LIMIT]
    spelling = random.choice(line.split(" / ")).strip()
    return re.sub(r"\s*\([^)]*\.\)\s*$", "", spelling)  # drop a trailing "(n.)" tag

recent_idle_zoogs = []  # in memory only, so idle statuses don't add commits to the repo
pondering_line = None   # the Zoogliography line the "💭 Pondering" status is showing right now, if any

IDLE_LABELS = {
    'playing': '🎮 Playing',
    'watching': '📺 Watching',
    'listening': '🎵 Listening to',
    'competing': '🏆 Competing in',
    'reading': '📖 Reading',
    'pondering': '💭 Pondering',
}

last_idle_choice = None   # so the next idle status is never the same one again

def build_idle_activity(only=None):
    """A random idle status. `only` = pick from just that group, like 'zoog'."""
    global pondering_line, last_idle_choice
    while True:
        category = only or random.choices(
            list(CATEGORY_WEIGHTS.keys()),
            weights=list(CATEGORY_WEIGHTS.values()),
            k=1
        )[0]
        kind, name = random.choice(IDLE_ACTIVITIES[category])
        if (kind, name) != last_idle_choice or kind == 'pondering':   # pondering gets a different zoog each time
            break
    last_idle_choice = (kind, name)
    pondering_line = None
    if kind == 'pondering':
        zoog = pick_zoog(recent_idle_zoogs)
        if zoog:
            pondering_line = recent_idle_zoogs[-1]
            wording = random.choices(list(ZOOG_STATUSES), weights=list(ZOOG_STATUSES.values()), k=1)[0]
            kind, name = 'text', wording.format(zoog=zoog)
        else:
            name = 'the Unicyclist Zoogliography'   # the zoog list couldn't be read
    label = name if kind == 'text' else f"{IDLE_LABELS[kind]} {name}"
    label = label[:128]  # Discord's status length limit

    # Reading, pondering and plain text have no real Discord activity type, so they're custom statuses.
    if kind in ('text', 'reading', 'pondering'):
        return discord.CustomActivity(name=label)

    types = {
        'playing': discord.ActivityType.playing,
        'watching': discord.ActivityType.watching,
        'listening': discord.ActivityType.listening,
        'competing': discord.ActivityType.competing,
    }
    return discord.Activity(type=types[kind], name=label)

IDLE_HOURS = 4   # an idle status appears after this many hours without a new word, and changes this often after that

def load_update_note() -> str:
    """What the newest update was, or "" if it went live over IDLE_HOURS ago (so a later restart doesn't show old news)."""
    try:
        deployed, note = (Path(__file__).parent / "update_note.txt").read_text(encoding="utf-8").split("\n")[:2]
        fresh = datetime.now(timezone.utc).timestamp() - int(deployed) < IDLE_HOURS * 3600
        return note.strip() if fresh else ""
    except (OSError, ValueError):
        return ""

update_note = load_update_note()   # cleared once a word is added, since that takes over the status

def normal_status(latest_version) -> discord.BaseActivity:
    """The status after a restart: what the update was, or else the dictionary's version."""
    if update_note.lower() == "zoog":   # "Status: zoog" in the commit asks for a zoog status instead of a note
        return build_idle_activity(only='zoog')
    return discord.CustomActivity(name=f"🆕 {update_note}" if update_note else f"📖 Dictionary {latest_version}")

# Tracks when a word was last successfully added, to know when to switch
# to an idle activity. Resets on bot restart since it's in-memory only.
last_word_time = datetime.now(timezone.utc)
idle_active = False
idle_changed_at = last_word_time   # when the current idle status was put up
holiday_active = False   # whether a HOLIDAY_STATUSES line has been put up

@tasks.loop(minutes=30)
async def idle_status_checker():
    global idle_active, idle_changed_at, holiday_active, pondering_line
    now = datetime.now(timezone.utc)
    quiet_time = now - last_word_time
    today = datetime.now(CENTRAL)
    holiday = HOLIDAY_STATUSES.get((today.month, today.day))
    if holiday:
        # Put up again at every check, so it comes back about an hour after a new word or a restart
        if quiet_time >= timedelta(hours=1):
            await bot.change_presence(activity=discord.CustomActivity(name=holiday))
            holiday_active = True
            pondering_line = None
        return
    if holiday_active:   # the day is over, so go back to the usual statuses
        holiday_active = idle_active = False
        if quiet_time < timedelta(hours=IDLE_HOURS):
            await bot.change_presence(activity=normal_status(dict_manager.find_latest_version()))
    # The spare minute keeps a check that runs a moment early from waiting for the next one, 30 minutes later
    if idle_active and now - idle_changed_at < timedelta(hours=IDLE_HOURS, minutes=-1):
        return
    if quiet_time >= timedelta(hours=IDLE_HOURS):
        await bot.change_presence(activity=build_idle_activity())
        idle_active = True
        idle_changed_at = now

# ---------------- Streak nudge ----------------

CENTRAL = ZoneInfo("America/Chicago")
ADD_TERM_RE = re.compile(r"with new term '(.+?)'")

def to_central_date(iso_timestamp):
    """GitHub timestamps are UTC. Convert to Central before taking the date."""
    dt = datetime.fromisoformat(iso_timestamp.replace("Z", "+00:00"))
    return dt.astimezone(CENTRAL).strftime("%Y-%m-%d")

def get_word_counts():
    """Returns how many words were added on each Central date, like {"2026-12-29": 9}."""
    counts = {}
    for c in github_api.list_commits():
        if ADD_TERM_RE.search(c["commit"]["message"]):
            day = to_central_date(c["commit"]["author"]["date"])
            counts[day] = counts.get(day, 0) + 1
    return counts

def get_word_days():
    """Returns the set of Central dates (YYYY-MM-DD) that had a word added."""
    return set(get_word_counts())

def compute_active_streak(word_days):
    """Counts consecutive days ending yesterday (Central) with a word added."""
    today = datetime.now(CENTRAL).date()
    day = today - timedelta(days=1)
    streak = 0
    while day.strftime("%Y-%m-%d") in word_days:
        streak += 1
        day -= timedelta(days=1)
    return streak

def days_since_last_word(word_days):
    """Days since the most recent word was added (Central time), or None if never."""
    if not word_days:
        return None
    last_day = datetime.strptime(max(word_days), "%Y-%m-%d").date()
    return (datetime.now(CENTRAL).date() - last_day).days

# Any run of emojis in a reminder; the emergency reminder swaps each one for a single 🚨.
EMOJI_RUN = re.compile("[\U0001F000-\U0001FAFF\u2300-\u23FF\u2600-\u27BF\u2B00-\u2BFF\u203C\u2049\uFE0F\u200D]+")

# Reminders that get their own emergency wording instead of the 🚨 swap (regular message: emergency message).
EMERGENCY_VERSIONS = {
    "{days} 📅. 🤔💭👀🧐🫵✍️📄❔🙏😊⁉️": "🚨 {days} 📅 🚨 ⏰😱🫵✍️📄🙏😭⁉️ 🚨",
}

def build_nudge_message(days, pool=None, recent=None, emergency=False):
    """`recent` = the nudge state's list of recently suggested zoogs (updated in place).
    `emergency` = use 🚨 instead of the usual emojis and suggest 3 zoogs instead of 1."""
    if pool is None:
        pool = NUDGE_MESSAGES
    category = random.choices(
        list(NUDGE_CATEGORY_WEIGHTS.keys()),
        weights=list(NUDGE_CATEGORY_WEIGHTS.values()),
        k=1
    )[0]
    template = random.choice(pool[category])
    message = template.format(days=days)
    if emergency:
        if template in EMERGENCY_VERSIONS:
            message = EMERGENCY_VERSIONS[template].format(days=days)
        else:
            message = EMOJI_RUN.sub("🚨", message)
            if "🚨" not in message:
                message = "🚨 " + message
        recent = recent if recent is not None else []
        zoogs = [pick_zoog(recent) for _ in range(3)]
        if all(zoogs):
            message += f" How about {zoogs[0]}? {zoogs[1]}??? maybe {zoogs[2]}?!?"
        return message
    zoog = pick_zoog(recent if recent is not None else [])
    if zoog:
        message += f" How about {zoog}?"
    return message

def load_nudge_state():
    return github_api.get_json_file(
        NUDGE_STATE_FILE, {"enabled": True, "last_nudge_date": None}
    )

def save_nudge_state(state):
    return github_api.create_or_update_file(
        NUDGE_STATE_FILE,
        json.dumps(state, indent=2),
        "Update nudge state"
    )

streak_checked_day = None   # the last day the streak was checked (only the first word of a day makes it longer)

async def celebrate_streak(message, term, day):
    """Replies to the word that brings the streak to 25, 50, 75... days, with a few stats (see src/milestones.py)."""
    global streak_checked_day
    if streak_checked_day == day:
        return
    streak_checked_day = day
    try:
        counts = await asyncio.to_thread(get_word_counts)   # in the background, because this takes a while
        if not counts:
            streak_checked_day = None   # GitHub didn't answer, so the next word tries again
            return
        counts.setdefault(str(day), 1)   # GitHub can take a few seconds to list the newest word
        text = streak_message(term, counts, day)
        if not text:
            return
        state = load_nudge_state()
        if state.get("last_streak_celebration") == str(day):
            return   # already celebrated before a restart
        state["last_streak_celebration"] = str(day)   # saved first, so a restart can't send it twice
        save_nudge_state(state)
        await message.reply(text, mention_author=False)
    except Exception as e:
        logger.error(f"Couldn't celebrate the streak: {e}")

# The nudge goes out at a random minute between 7:00 and 7:59 PM CT. The chosen minute is saved in
# nudge state ("nudge_plan") so a restart keeps the same time instead of picking a new one.
NUDGE_WINDOW_START = time(19, 0)
NUDGE_WINDOW_END = time(20, 0)
nudge_plan = None   # in-memory copy of today's plan, so the state file isn't read every minute


@tasks.loop(minutes=1)
async def streak_nudge():
    global nudge_plan
    now = datetime.now(CENTRAL)
    if not (NUDGE_WINDOW_START <= now.time() < NUDGE_WINDOW_END):
        return
    today_str = now.strftime("%Y-%m-%d")
    if not nudge_plan or nudge_plan.get("date") != today_str:
        state = load_nudge_state()
        nudge_plan = state.get("nudge_plan")
        if not nudge_plan or nudge_plan.get("date") != today_str:
            nudge_plan = {"date": today_str, "at": f"19:{random.randint(0, 59):02d}", "done": False}
            state["nudge_plan"] = nudge_plan
            save_nudge_state(state)
    if nudge_plan.get("done") or now.strftime("%H:%M") < nudge_plan["at"]:
        return
    nudge_plan["done"] = True   # in memory; send_streak_nudge's own date check stops repeats after a restart
    await send_streak_nudge()


async def send_streak_nudge():
    state = load_nudge_state()
    if not state.get("enabled", True):
        return

    today_str = datetime.now(CENTRAL).strftime("%Y-%m-%d")
    if state.get("last_nudge_date") == today_str:
        return  # already nudged today (restart or double fire)

    word_days = get_word_days()
    if today_str in word_days:
        return  # a word was already added today

    channel = bot.get_channel(NUDGE_CHANNEL_ID)
    if channel is None:
        logger.error(f"Nudge channel {NUDGE_CHANNEL_ID} not found")
        return

    # Dry spell: 10+ days with no words. Sent once per dry spell.
    gap = days_since_last_word(word_days)
    if gap is not None and gap >= DRY_SPELL_DAYS:
        last_word_day = max(word_days)
        if state.get("last_dry_spell_word_day") == last_word_day:
            return  # already sent the dry-spell message for this gap
        state["last_nudge_date"] = today_str
        state["last_dry_spell_word_day"] = last_word_day
        message = build_nudge_message(gap, DRY_SPELL_MESSAGES, state.setdefault("recent_zoogs", []))
        save_nudge_state(state)
        await channel.send(message)
        return

    streak = compute_active_streak(word_days)
    if streak < 1:
        return

    # Save the "sent today" marker first so a double fire can't duplicate.
    state["last_nudge_date"] = today_str
    message = build_nudge_message(streak, recent=state.setdefault("recent_zoogs", []))
    save_nudge_state(state)
    await channel.send(message)

# Emergency reminder: 11:30 PM CT, only if there is still no word today. Like the regular reminder, it
# needs a streak to save, or a dry-spell message sent earlier today (so long dry spells don't get one every night).
@tasks.loop(time=time(23, 30, tzinfo=CENTRAL))
async def emergency_nudge():
    state = load_nudge_state()
    if not state.get("enabled", True):
        return

    today_str = datetime.now(CENTRAL).strftime("%Y-%m-%d")
    if state.get("last_emergency_date") == today_str:
        return  # already sent today

    word_days = get_word_days()
    if today_str in word_days:
        return  # a word was already added today

    channel = bot.get_channel(NUDGE_CHANNEL_ID)
    if channel is None:
        logger.error(f"Nudge channel {NUDGE_CHANNEL_ID} not found")
        return

    days, pool = compute_active_streak(word_days), NUDGE_MESSAGES
    if days < 1:
        days, pool = days_since_last_word(word_days), DRY_SPELL_MESSAGES
        if days is None or days < DRY_SPELL_DAYS or state.get("last_nudge_date") != today_str:
            return

    # Save the "sent today" marker first so a restart can't duplicate it.
    state["last_emergency_date"] = today_str
    message = build_nudge_message(days, pool, state.setdefault("recent_zoogs", []), emergency=True)
    save_nudge_state(state)
    await channel.send(message)

# The dictionary's birthday: the moment the first word, "forbonk", was coined
# (Apr 17, 2024 at 9:09 AM CT). The bot celebrates at that time every Apr 17,
# as a reply to the original forbonk message.
DICTIONARY_BIRTHDAY = (4, 17)
DICTIONARY_BIRTH_YEAR = 2024
FORBONK_MESSAGE_ID = 1230158288520216637


def ordinal(n: int) -> str:
    """1 -> 1st, 2 -> 2nd, 3 -> 3rd, 4 -> 4th, 11 -> 11th, 22 -> 22nd ..."""
    if 10 <= n % 100 <= 20:
        return f"{n}th"
    return f"{n}{ {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th') }"

@tasks.loop(time=time(hour=9, minute=9, tzinfo=CENTRAL))
async def dictionary_birthday():
    now = datetime.now(CENTRAL)
    if (now.month, now.day) != DICTIONARY_BIRTHDAY:
        return
    state = load_nudge_state()
    if state.get("last_birthday_year") == now.year:
        return  # already celebrated this year (restart or double fire)
    channel = bot.get_channel(NUDGE_CHANNEL_ID)
    if channel is None:
        logger.error(f"Birthday channel {NUDGE_CHANNEL_ID} not found")
        return
    state["last_birthday_year"] = now.year
    save_nudge_state(state)
    text = f"Happy {ordinal(now.year - DICTIONARY_BIRTH_YEAR)} birthday unicyclist dictionary!!!!!!"
    try:
        # Reply to the forbonk message. mention_author=False so it doesn't ping whoever posted it.
        forbonk = await channel.fetch_message(FORBONK_MESSAGE_ID)
        await forbonk.reply(text, mention_author=False)
    except discord.HTTPException as e:
        logger.warning(f"Couldn't reply to the forbonk message ({e}), posting normally instead")
        await channel.send(text)

# New mini crossword: the website (dictionary-versions repo, GitHub Actions) tries to build one every
# night just after midnight CT and saves it to site/crosswords.json. Most nights nothing fits, so
# the bot checks that file once a day at 6 AM CT and posts only if there's a puzzle for today.
CROSSWORD_CHANNEL_ID = 1064594506386772048
CROSSWORD_URL = "https://cyclexicon.is-cool.dev/crossword.html"
CROSSWORD_ARCHIVE_FILE = "site/crosswords.json"
CROSSWORD_MESSAGES = [
    "🧩 There's a new mini crossword today! It's a {size}: {url}",
    "🧩 Today's mini crossword is up ({size}). Give it a try: {url}",
    "🧩 The words fit together today, so there's a {size} mini crossword: {url}",
]


def pick_crossword_word(max_len):
    """Random existing dictionary word that could be a crossword answer, using the same rule as
    dictionary-versions/scripts/make_crossword.py build_word_list: only letters, spaces, hyphens and
    apostrophes, 3 to 12 letters once those are removed, has a definition. One spelling of "a / b"
    entries. Also no longer than the puzzle (max_len). Returns None if nothing fits."""
    entries = dict_manager.get_all_entries(dict_manager.find_latest_version())
    options = []
    for e in entries:
        if not (e.definition or "").strip():
            continue
        for spelling in re.split(r"\s+/\s+", e.term):
            if re.fullmatch(r"[A-Za-z' -]+", spelling) and 3 <= len(re.sub(r"[^A-Za-z]", "", spelling)) <= min(12, max_len):
                options.append(spelling.strip())
    return random.choice(options) if options else None


@tasks.loop(time=time(hour=6, minute=0, tzinfo=CENTRAL))
async def crossword_announcer():
    today = datetime.now(CENTRAL).strftime("%Y-%m-%d")
    archive = github_api.get_json_file(CROSSWORD_ARCHIVE_FILE, {"puzzles": []})
    puzzle = next((p for p in archive.get("puzzles", []) if p.get("id") == today), None)
    if not puzzle:
        return
    state = load_nudge_state()
    if state.get("last_crossword_announced") == today:
        return  # already posted today's puzzle
    channel = bot.get_channel(CROSSWORD_CHANNEL_ID)
    if channel is None:
        logger.error(f"Crossword channel {CROSSWORD_CHANNEL_ID} not found")
        return
    state["last_crossword_announced"] = today
    save_nudge_state(state)   # saved before sending so a restart can't post it twice
    size = f"{puzzle.get('rows')}×{puzzle.get('cols')}"
    message = random.choice(CROSSWORD_MESSAGES).format(size=size, url=CROSSWORD_URL)
    word = pick_crossword_word(max(puzzle.get('rows') or 12, puzzle.get('cols') or 12))
    if word:
        message += f"\nDo you think {word} will be in it?"
    await channel.send(message)


# GitHub token expiry: when a token expires, saving just stops without any error in Discord.
# Every day at 10 AM CT the bot checks
#   - its own token (YOUR_GITHUB_PAT): GitHub puts the expiry date in a header on every reply, and
#   - the website's ZOOG_WRITE_TOKEN (a GitHub Actions secret the bot can't read): the site build
#     saves its expiry to token_status.json on the website.
# It DMs the owner once when 7 days are left, once at 1 day left, and once if a token already stopped working.
OWNER_USER_ID = 915447291949752361
TOKEN_STATUS_URL = "https://cyclexicon.is-cool.dev/token_status.json"
TOKEN_WARN_DAYS = (7, 1)
_token_warned_memory = {}   # fallback if the state file can't be saved (e.g. the bot's own token is dead)


def _days_left(expires: str):
    """'2027-01-15 06:00:00 UTC' -> whole days from now until then (negative if already past)."""
    when = datetime.strptime(expires.replace(" UTC", ""), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    return (when - datetime.now(timezone.utc)).total_seconds() / 86400


def _check_tokens():
    """Returns {token name: expiry text or "invalid"} for the tokens that could be checked."""
    import requests
    found = {}
    try:
        resp = requests.get(f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}",
                            headers=github_api.headers, timeout=30)
        if resp.status_code == 401:
            found["the bot's YOUR_GITHUB_PAT (Fly.io secret)"] = "invalid"
        elif resp.headers.get("github-authentication-token-expiration"):
            found["the bot's YOUR_GITHUB_PAT (Fly.io secret)"] = resp.headers["github-authentication-token-expiration"]
    except Exception as e:
        logger.warning(f"Token check: couldn't reach GitHub: {e}")
    try:
        site = requests.get(TOKEN_STATUS_URL, timeout=30).json()
        for name, expires in (site.get("tokens") or {}).items():
            if expires:
                found[f"the website's {name} (GitHub Actions secret)"] = expires
    except Exception as e:
        logger.warning(f"Token check: couldn't read {TOKEN_STATUS_URL}: {e}")
    return found


@tasks.loop(time=time(hour=10, minute=0, tzinfo=CENTRAL))
async def token_expiry_check():
    tokens = await asyncio.to_thread(_check_tokens)
    if not tokens:
        return
    state = load_nudge_state()
    warned = state.get("token_warnings", {})
    to_send = []
    for name, expires in tokens.items():
        if expires == "invalid":
            level, text = "dead", f"⚠️ GitHub is rejecting {name}. It has expired or was revoked, so saving is broken until you make a new one and replace it."
        else:
            days = _days_left(expires)
            if days <= 0:
                level, text = "dead", f"⚠️ {name} expired on {expires}. Saving is broken until you make a new one and replace it."
            else:
                limits = [d for d in TOKEN_WARN_DAYS if days <= d]
                if not limits:
                    continue
                level = f"{min(limits)}d"
                text = f"⏳ {name} expires in {max(1, round(days))} day{'s' if round(days) != 1 else ''} ({expires}). Make a new one and replace it before then."
        key = f"{name}|{expires}"
        if warned.get(key) == level or _token_warned_memory.get(key) == level:
            continue
        warned[key] = level
        _token_warned_memory[key] = level
        to_send.append(text)
    if not to_send:
        return
    state["token_warnings"] = warned
    save_nudge_state(state)
    try:
        owner = await bot.fetch_user(OWNER_USER_ID)
        await owner.send("\n".join(to_send))
    except discord.HTTPException as e:
        logger.error(f"Couldn't DM the owner about token expiry: {e}")


@bot.event
async def on_ready():
    logger.info(f'Logged in as {bot.user}')

    # Check for required environment variables
    if not DISCORD_TOKEN:
        logger.error("Required environment variable DISCORD_TOKEN is missing.")
        await bot.change_presence(activity=discord.Game("❌ Missing Discord Token"))
        await bot.close()
        return

    # Test GitHub connection
    try:
        latest = dict_manager.find_latest_version()
        logger.info(f"Successfully connected to GitHub. Latest version: {latest}")
        # Show what the update was, or the latest version if there was no recent update
        await bot.change_presence(activity=normal_status(latest))
    except Exception as e:
        logger.error(f"Failed to connect to GitHub during startup: {e}")
        await bot.change_presence(activity=discord.Game("❌ GitHub connection failed"))

    # Add the command cog to the bot
    try:
        cog = DictionaryCommands(bot, dict_manager)
        await bot.add_cog(cog)
        logger.info("DictionaryCommands cog loaded successfully.")
        
        # List all loaded commands for debugging
        command_names = [cmd.name for cmd in bot.commands]
        logger.info(f"Loaded commands: {command_names}")
    except Exception as e:
        logger.error(f"Failed to load DictionaryCommands cog: {e}")
        await bot.change_presence(activity=discord.Game("❌ Commands failed to load"))
        # Log the full traceback for debugging
        import traceback
        logger.error(f"Full error: {traceback.format_exc()}")

    if not idle_status_checker.is_running():
        idle_status_checker.start()

    if not streak_nudge.is_running():
        streak_nudge.start()

    if not emergency_nudge.is_running():
        emergency_nudge.start()

    if not dictionary_birthday.is_running():
        dictionary_birthday.start()

    if not crossword_announcer.is_running():
        crossword_announcer.start()

    if not token_expiry_check.is_running():
        token_expiry_check.start()

    # Find a suitable channel to send a welcome message
    welcome_sent = False
    for guild in bot.guilds:
        logger.info(f"Checking guild: {guild.name}")
        for channel in guild.text_channels:
            if channel.permissions_for(guild.me).send_messages:
                try:
                    # message = await channel.send("📖 Dictionary Bot is online and ready!")
                    logger.info(f"Welcome message sent to {channel.name} in {guild.name}")
                    
                    # Delete the message after 2 seconds
                    # await asyncio.sleep(2)
                    # await message.delete()
                    
                    welcome_sent = True
                    break
                except discord.errors.Forbidden:
                    logger.warning(f"Forbidden to send message in {channel.name}")
                    continue
                except Exception as e:
                    logger.error(f"Error sending welcome message to {channel.name}: {e}")
                    continue
        if welcome_sent:
            break
    
    if not welcome_sent:
        logger.warning("Could not find a channel to send a welcome message to.")
        await bot.change_presence(activity=discord.Game("⚠️ No channel access"))
# Patterns that suggest a message is (an attempt at) a dictionary entry
ENTRY_INDICATORS = [
    r'\([^)]*\)\s*-',  # (pos) - definition pattern
    r'\w+\s*\([^)]*\)\s*-\s*.+',  # word (pos) - definition
    r'Ety(?:m(?:ol(?:ogy)?)?)?(?:\.\s*:?|\s*:)',  # Etymology section (Etymology:, Etymol:, Etym:, Ety:)
    r'Pr(on(unciation)?)?:\s*',  # Pronunciation line (Pronunciation:, Pron:, Pr:)
    r'Ex:\s*',  # Examples
]

def looks_like_entry(text):
    return any(re.search(pattern, text, re.IGNORECASE) for pattern in ENTRY_INDICATORS)

async def clear_entry_errors(message):
    """Removes the bot's ❌ and its error replies from a message (used once the message is edited)."""
    try:
        await message.remove_reaction('❌', bot.user)
    except discord.HTTPException:
        pass  # there was no ❌ to remove
    try:
        async for reply in message.channel.history(limit=50, after=message):
            if reply.author == bot.user and reply.reference and reply.reference.message_id == message.id:
                await reply.delete()
    except discord.HTTPException:
        pass

# Message id -> what a message said before an edit that could not be saved. The next edit is compared with that
# text, so the changes that weren't saved aren't forgotten.
unsaved_edits = {}

async def handle_entry_message(message, edited=False, previous_text=None):
    """Turns a message into a dictionary entry: a new word, or (for an edited message) an update of
    the word that message added earlier. Returns True if the message was an entry the bot understood.
    previous_text is what an edited message said before the edit, if the bot still remembers it."""
    global last_word_time, idle_active, pondering_line, update_note
    from .dictionary_parser import parse_message_as_entry, message_model

    content = message.content.strip()
    if not looks_like_entry(content):
        return False

    logger.info("Message appears to contain dictionary entry format")
    if edited:
        previous_text = unsaved_edits.pop(message.id, previous_text)
        unsaved_edits[message.id] = previous_text   # taken out again once this edit is saved

    # An edited message starts fresh: the bot's old ❌ and error replies come off
    if edited:
        await clear_entry_errors(message)

    parsed_entry = parse_message_as_entry(content)

    if not parsed_entry:
        logger.info("Message had definition indicators but couldn't be parsed as entry")
        # Maybe send a helpful message about format if it really looks like they're trying
        if re.search(r'\([^)]*\)\s*-', content):
            await message.reply("📝 I detected what looks like a dictionary entry, but couldn't parse it. Make sure it follows the format: `word (pos) - definition` (extras: `+ another meaning`, `Ex: example`, `(v.) - other part of speech`, `Etymology: ...` or `Ety: ...`, `Pron: ...`, `Syn: ...`, `Ant: ...`, `Derived: ...`, `See also: ...`). You can fix it by editing your message and I'll try again.", mention_author=False)
        return False

    logger.info(f"Successfully parsed entry: {parsed_entry.term} ({parsed_entry.pos})")

    try:
        # An edited message that already added a word updates that word instead of adding another
        old_term = dict_manager.get_entry_message_term(message.id) if edited else None
        before = parse_message_as_entry(previous_text) if old_term and previous_text else None
        if before and before.term == parsed_entry.term:
            parsed_entry.term = old_term   # the poster didn't touch the word itself, so keep its current name

        # Words posted right after each other: GitHub can still hand back the copy from before the last save
        # for a few seconds, so that save gets refused (409). Wait and try again with a fresh copy.
        for attempt in range(4):
            dict_manager.github.last_status = None
            if old_term:
                success = dict_manager.replace_entry(
                    old_term,
                    parsed_entry.term,
                    parsed_entry.pos,
                    parsed_entry.definition,
                    pronunciation=parsed_entry.pronunciation,
                    etymology=parsed_entry.etymology,
                    sections=parsed_entry.sections,
                    related=parsed_entry.related,
                    new=message_model(parsed_entry),
                    before=message_model(before) if before else None
                )
            else:
                success = dict_manager.add_entry(
                    parsed_entry.term,
                    parsed_entry.pos,
                    parsed_entry.definition,
                    pronunciation=parsed_entry.pronunciation,
                    etymology=parsed_entry.etymology,
                    sections=parsed_entry.sections,
                    related=parsed_entry.related
                )
            if success or dict_manager.github.last_status not in (409, 422) or attempt == 3:
                break
            logger.info(f"Save of '{parsed_entry.term}' was refused (GitHub still catching up), retrying")
            await asyncio.sleep(2 * (attempt + 1))

        if success:
            unsaved_edits.pop(message.id, None)
        if success and old_term:
            if old_term != parsed_entry.term:
                dict_manager.save_entry_message(message.id, parsed_entry.term)
            await message.add_reaction('✅')
            logger.info(f"Successfully updated entry: {old_term} -> {parsed_entry.term}")
            if old_term.lower() != parsed_entry.term.lower():   # renamed: the new word may be a zoog
                await announce_dezoog(message.channel, parsed_entry.term)
            await asyncio.sleep(4)
            await message.remove_reaction('✅', bot.user)
        elif success:
            dict_manager.save_entry_message(message.id, parsed_entry.term)

            last_word_time = datetime.now(timezone.utc)
            word_day = last_word_time.astimezone(CENTRAL).date()
            idle_active = False

            truncated_term = parsed_entry.term if len(parsed_entry.term) <= 50 else parsed_entry.term[:47] + '...'

            await message.add_reaction('✅')
            logger.info(f"Successfully added entry: {parsed_entry.term}")

            latest_version = dict_manager.find_latest_version()
            entries = dict_manager.get_all_entries(latest_version)
            word_number = len(entries)
            status_text = f"🔤 #{word_number}: {truncated_term}"
            await bot.change_presence(activity=discord.CustomActivity(name=status_text))
            update_note = ""
            await announce_dezoog(message.channel, parsed_entry.term)
            pondering_line = None   # the status no longer shows the pondered zoog

            # Every 100th word gets a celebration reply (a gold image every 500th), see src/milestones.py
            text, image = milestone_message(word_number, parsed_entry.term)
            if text:
                await message.reply(text, mention_author=False)
            elif image:
                await message.reply(file=image, mention_author=False)   # the image only, no text

            # Remove the reaction after 4 seconds
            await asyncio.sleep(4)
            await message.remove_reaction('✅', bot.user)
            await celebrate_streak(message, parsed_entry.term, word_day)
        else:
            await message.add_reaction('❌')
            if old_term:
                reason = dict_manager.github.last_error
                await message.reply(f"❌ Could not update '{old_term}'. " + (reason or "It may no longer be in the dictionary, or the new word may already exist."), mention_author=False)
                logger.warning(f"Failed to update entry: {old_term}")
            else:
                reason = dict_manager.github.last_error   # empty when GitHub didn't complain (e.g. the word already exists)
                await message.reply(f"❌ Could not add '{parsed_entry.term}'. " + (reason or "It may already exist (words added before editing was supported can't be updated from their message) or there was an error."), mention_author=False)
                logger.warning(f"Failed to add entry: {parsed_entry.term}")

    except Exception as e:
        logger.error(f"Error adding entry '{parsed_entry.term}': {e}")
        await message.add_reaction('❌')
        await message.reply(f"❌ An error occurred while adding '{parsed_entry.term}': {str(e)}", mention_author=False)

    return True

# Replies are handled one at a time, so a quick edit or delete waits until the reply itself is saved
reply_lock = asyncio.Lock()

def read_reply(content):
    """What a reply adds, and the word on its first line if it names one. (None, None) if it isn't an addition."""
    from .dictionary_parser import parse_additions, addition_items
    additions, chosen = parse_additions(content), None
    if additions is None and "\n" in content.strip():
        # If one message coined several words, the first line of the reply can say which one is meant
        first, rest = content.strip().split("\n", 1)
        additions, chosen = parse_additions(rest), first.strip().rstrip(":").strip().lower()
    return (addition_items(additions), chosen) if additions else (None, None)

async def change_entry(term, additions, reworded=(), removed=()):
    """Saves a reply's changes to a word. Returns "" or the reason it failed."""
    for attempt in range(4):   # GitHub can refuse a save made right after another one, so try again
        dict_manager.github.last_status = None
        problem = dict_manager.add_to_entry(term, additions, reworded, removed)
        if not problem or dict_manager.github.last_status not in (409, 422) or attempt == 3:
            return problem
        await asyncio.sleep(2 * (attempt + 1))

async def remember_reply(message_id, record):
    """Saves what a reply added, so it can be edited or undone later (record = None forgets it)."""
    for attempt in range(4):
        if dict_manager.save_reply_additions(message_id, record):
            return
        await asyncio.sleep(2 * (attempt + 1))

async def show_check(message):
    """Shows ✅ on a message for 4 seconds."""
    try:
        await message.add_reaction('✅')
        await asyncio.sleep(4)
        await message.remove_reaction('✅', bot.user)
    except discord.HTTPException as e:   # e.g. the reply was deleted; the word was still saved
        logger.warning(f"Couldn't show or remove the ✅ on a reply: {e}")

async def handle_reply_addition(message):
    """A reply to the message that coined a word can add to that word ("Ex: ...", "+ another meaning", "Syn: ...").
    Returns True if the reply was an addition. Any other reply is left alone."""
    if not message.reference or not message.reference.message_id:
        return False
    additions, chosen = read_reply(message.content)
    if not additions:
        return False
    saved = False
    try:
        async with reply_lock:
            terms = dict_manager.terms_for_message(message.reference.message_id)
            if chosen is not None:
                terms = [t for t in terms if chosen in [t.lower()] + [p.strip().lower() for p in re.split(r"\s+/\s+", t)]]
            if not terms:
                return False
            if len(terms) > 1:
                await message.reply(f"📝 That message coined {len(terms)} words: {', '.join(terms)}. "
                                    "Reply again with the word you mean on the first line.", mention_author=False)
                return True
            dict_manager.reply_additions()   # stops here if the bot can't keep track of replies right now
            problem = await change_entry(terms[0], additions)
            if problem:
                await message.add_reaction('❌')
                await message.reply(f"❌ Could not add to '{terms[0]}'. {problem}", mention_author=False)
            else:
                saved = True
                await remember_reply(message.id, {"term": terms[0], "chosen": chosen, "items": additions})
    except Exception as e:
        logger.error(f"Error adding to a word from a reply: {e}")
        await message.add_reaction('❌')
        await message.reply(f"❌ An error occurred while adding to the word: {e}", mention_author=False)
    if saved:
        await show_check(message)
    return True

async def handle_reply_edit(message):
    """Someone edited a reply. If it added to a word, the word is changed to match; only that reply's own lines are touched.
    Returns True if there is nothing else to do with the message."""
    from .dictionary_parser import compare_additions
    additions, chosen = read_reply(message.content)
    saved = False
    try:
        async with reply_lock:
            tracked = dict_manager.reply_additions()
            record = tracked["replies"].get(str(message.id))
            if record:
                await clear_entry_errors(message)
                term = next(iter(dict_manager.current_names([record["term"]])), None)
                reworded = removed = added = []
                if not term:
                    problem = f"'{record['term']}' isn't in the dictionary anymore."
                elif not additions:
                    problem = "The reply doesn't look like an addition anymore, so nothing was changed. Delete the reply to undo it."
                elif chosen != record.get("chosen"):
                    problem = "The word on the first line changed. Delete this reply and post a new one instead."
                else:
                    unchanged, reworded, removed, added = compare_additions(record["items"], additions)
                    if not (reworded or removed or added):
                        return True
                    problem = await change_entry(term, added, reworded, removed)
                if problem:
                    await message.add_reaction('❌')
                    await message.reply(f"❌ Could not update '{term or record['term']}'. {problem}", mention_author=False)
                else:
                    saved = True
                    items = unchanged + [new for _, new in reworded] + added
                    await remember_reply(message.id, {"term": term, "chosen": chosen, "items": items})
                    if any(a.get("left") for a in removed):
                        await message.reply(f"⚠️ Some of what you took out of this reply was changed or built on since, so it stayed in '{term}'. Use the wiki to remove it.", mention_author=False)
    except Exception as e:
        logger.error(f"Error updating a word from an edited reply: {e}")
        if not additions:
            return False   # most likely an ordinary reply, so no error is shown on it
        await message.add_reaction('❌')
        await message.reply(f"❌ An error occurred while updating the word: {e}", mention_author=False)
        return True
    if saved:
        await show_check(message)
    if record:
        return True
    if not additions:
        return False
    # Nothing was saved from this reply before, so a fixed-up one counts as new. Replies from before the bot
    # kept track are left alone, because their lines may already be in the entry.
    if message.created_at >= datetime.fromisoformat(tracked["since"]):
        await clear_entry_errors(message)
        await handle_reply_addition(message)
    return True

# Updated @bot.event on_message function for src/main.py

@bot.event
async def on_message(message):
    # Ignore messages from the bot itself
    if message.author == bot.user:
        return

    # Log every message the bot sees (but limit length for readability)
    content_preview = message.content[:100] + "..." if len(message.content) > 100 else message.content
    logger.info(f'Message from {message.author}: {content_preview}')

    # Clean the message content
    content = message.content.strip()
    
    # Skip empty messages
    if not content:
        await bot.process_commands(message)
        return

    # Passive "zoog: " detection -- separate from dictionary entry
    # parsing. Anything after the prefix gets appended to Zoogliography.txt.
    zoog_match = re.match(r'^zoog:\s*(.+)$', content, re.IGNORECASE | re.DOTALL)
    
    if zoog_match:
        zoog_text = zoog_match.group(1).strip()
        if zoog_text:
            success = dict_manager.add_to_zoogliography(zoog_text)
            if success:
                await message.add_reaction('✅')
                await asyncio.sleep(4)
                await message.remove_reaction('✅', bot.user)
            else:
                await message.add_reaction('❌')
                await message.channel.send(f"❌ Could not add '{zoog_text}' to Zoogliography: {dict_manager.zoog_error or 'unknown error (check the bot logs).'}")
        else:
            await message.channel.send("📝 Add something after `zoog: ` to add it.")
        return  # don't fall through to entry parsing or commands

    # Passive "dezoog: " / "de-zoog: " detection -- removes a matching
    # line from Zoogliography.txt.
    dezoog_match = re.match(r'^de-?zoog:\s*(.+)$', content, re.IGNORECASE | re.DOTALL)
    if dezoog_match:
        dezoog_text = dezoog_match.group(1).strip()
        if dezoog_text:
            success = dict_manager.remove_from_zoogliography(dezoog_text)
            if success:
                await message.add_reaction('✅')
                await asyncio.sleep(4)
                await message.remove_reaction('✅', bot.user)
            else:
                await message.add_reaction('❌')
                await message.channel.send(f"❌ Could not remove '{dezoog_text}' from Zoogliography: {dict_manager.zoog_error or 'unknown error (check the bot logs).'}")
        else:
            await message.channel.send("📝 Add something after `dezoog: ` to remove it.")
        return

    # A reply to the message that coined a word can add to that word
    if await handle_reply_addition(message):
        return

    # Try to turn the message into a dictionary entry (a new word, or a fixed-up one)
    if await handle_entry_message(message):
        return  # Don't process commands if we've handled an entry

    # Process commands if the message is not an entry
    await bot.process_commands(message)

@bot.event
async def on_raw_message_edit(payload):
    """Runs when any message is edited, even an old one. Only edits that look like a dictionary entry do anything."""
    data = payload.data
    content = (data.get('content') or '').strip()
    # Skip updates that aren't real text edits (like a link preview appearing) and anything that isn't a reply or entry-shaped
    if not content or not data.get('edited_timestamp') or not (data.get('message_reference') or looks_like_entry(content)):
        return

    channel = bot.get_channel(payload.channel_id)
    try:
        if channel is None:
            channel = await bot.fetch_channel(payload.channel_id)
        message = await channel.fetch_message(payload.message_id)
    except discord.HTTPException:
        return
    if message.author == bot.user:
        return

    # Editing a reply that added to a word changes what it added
    if message.reference and await handle_reply_edit(message):
        return

    logger.info(f'Edited message from {message.author}')
    previous = payload.cached_message   # the message before this edit (only if it was posted since the bot last restarted)
    await handle_entry_message(message, edited=True, previous_text=previous.content if previous else None)

@bot.event
async def on_raw_message_delete(payload):
    """Deleting a reply that added to a word takes out what it added. Any other deleted message does nothing."""
    try:
        async with reply_lock:
            record = dict_manager.reply_additions()["replies"].get(str(payload.message_id))
            if not record:
                return
            term = next(iter(dict_manager.current_names([record["term"]])), None)
            items = [a for a in record["items"] if not a.get("skipped")]
            problem = await change_entry(term, [], removed=items) if term else f"'{record['term']}' isn't in the dictionary anymore."
            if not problem:
                await remember_reply(payload.message_id, None)
        channel = bot.get_channel(payload.channel_id) or await bot.fetch_channel(payload.channel_id)
        if problem:
            await channel.send(f"⚠️ Couldn't undo a deleted reply's addition to '{term or record['term']}'. {problem}")
        elif any(a.get("left") for a in items):
            await channel.send(f"⚠️ Some of what the deleted reply added to '{term}' was changed or built on since, so it stayed. Use the wiki to remove it.")
        else:
            await channel.send(f"🗑️ Removed what the deleted reply added to '{term}'.", delete_after=4)
    except Exception as e:
        logger.error(f"Error undoing a deleted reply: {e}")

@bot.event
async def on_command_error(ctx, error):
    """Handle command errors."""
    if isinstance(error, commands.CommandNotFound):
        await ctx.send(f"❓ Unknown command. Use `!help` to see available commands.")
    else:
        logger.error(f"Command error in {ctx.command}: {error}")
        await ctx.send(f"❌ An error occurred: {str(error)}")
        # Update status to show error briefly
        await bot.change_presence(activity=discord.Game("❌ Command error"))
        await asyncio.sleep(10)  # Show error for 10 seconds
        # Reset to normal status
        try:
            latest = dict_manager.find_latest_version()
            # Reset to a custom activity on command error
            await bot.change_presence(activity=normal_status(latest))
        except:
            await bot.change_presence(activity=discord.Game("📖 Dictionary Bot"))

# Start the bot
if __name__ == "__main__":
    if DISCORD_TOKEN:
        try:
            logger.info("Starting Discord bot...")
            bot.run(DISCORD_TOKEN)
        except discord.errors.LoginFailure as e:
            logger.error(f"Failed to log in to Discord: {e}")
            logger.error("Please ensure your DISCORD_TOKEN environment variable is set correctly.")
        except Exception as e:
            logger.error(f"Unexpected error starting bot: {e}")
    else:
        logger.error("DISCORD_TOKEN environment variable not set. Please set it in your Fly.io secrets.")
