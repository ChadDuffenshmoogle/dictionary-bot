# Milestone celebrations: when a new word makes the dictionary hit a round number.
#
# - Every 100th word (1,700, 1,800, ...): the bot replies to that word's message with a few stats.
# - Every 500th word (2,000, 2,500, ...): a bigger gold card instead, with the milestone word, its
#   definition, the stats, and the whole journey since the first word (forbonk, Apr 17, 2024).
#
# "How long since the last milestone" comes from the website's stats.json (cumulative_series: the
# dictionary's size on each day), so it's counted in whole days, Central time.
#
# FILE DEPENDENCIES:
# - src/main.py: calls milestone_message() after a new word is added.
# - src/discord_commands.py: !testmilestone uses the same function to preview both kinds.

from datetime import datetime
from typing import Optional, Tuple

import discord
import pytz
import requests

from .config import logger

MILESTONE_STEP = 100
BIG_MILESTONE_STEP = 500
STATS_URL = "https://chadduffenshmoogle.github.io/dictionary-versions/stats.json"
FIRST_WORD = "forbonk"
FIRST_WORD_DATE = datetime(2024, 4, 17).date()
GOLD = 0xF1C40F
CENTRAL = pytz.timezone("America/Chicago")


def is_milestone(total: int) -> bool:
    return total > 0 and total % MILESTONE_STEP == 0


def _day_reached(total: int) -> Optional[datetime]:
    """The first day the dictionary had at least `total` words, from the site's growth data."""
    try:
        series = requests.get(STATS_URL, timeout=15).json().get("cumulative_series", [])
    except Exception as e:
        logger.warning(f"Couldn't load stats.json for milestone stats: {e}")
        return None
    for point in series:
        if point.get("total", 0) >= total:
            return datetime.strptime(point["date"], "%Y-%m-%d").date()
    return None


def _pace(total: int, step: int) -> str:
    """'Took 41 days since 1,600 · about 2.4 words a day' (or a shorter line if the date is unknown)."""
    today = datetime.now(CENTRAL).date()
    previous = total - step
    since = _day_reached(previous) if previous > 0 else None
    if not since:
        return ""
    days = max(1, (today - since).days)
    return f"Took {days:,} day{'s' if days != 1 else ''} since {previous:,} · about {step / days:.1f} words a day"


def milestone_message(total: int, term: str, pos: str, definition: str) -> Tuple[Optional[str], Optional[discord.Embed]]:
    """What to reply with when the dictionary reaches `total` words: (text, None) for a normal
    milestone, (None, card) for every 500th, or (None, None) if `total` isn't a milestone."""
    if not is_milestone(total):
        return None, None
    if total % BIG_MILESTONE_STEP != 0:
        pace = _pace(total, MILESTONE_STEP)
        lines = [f"🎉 **{total:,} words!**"]
        lines.append((pace + " · " if pace else "") + f"next stop: {total + MILESTONE_STEP:,}")
        return "\n".join(lines), None

    card = discord.Embed(title=f"🎉 {total:,} WORDS! 🎉", color=GOLD)
    shown_def = definition if len(definition) <= 300 else definition[:297] + "..."
    card.description = f"**{term}**" + (f" *({pos})*" if pos else "") + f"\n{shown_def}"
    pace = _pace(total, BIG_MILESTONE_STEP)
    if pace:
        card.add_field(name=f"Since {total - BIG_MILESTONE_STEP:,}", value=pace, inline=False)
    journey_days = (datetime.now(CENTRAL).date() - FIRST_WORD_DATE).days
    card.add_field(name="The journey",
                   value=f"From *{FIRST_WORD}* on Apr 17, 2024 to {total:,} words in {journey_days:,} days",
                   inline=False)
    card.set_footer(text=f"Next stop: {total + BIG_MILESTONE_STEP:,}")
    return None, card
