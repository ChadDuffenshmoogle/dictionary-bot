# Milestone celebrations: when a new word makes the dictionary hit a round number.
#
# - Every 100th word (1,700, 1,800, ...): the bot replies to that word's message with a short text:
#   "🎉 *word* is the 1,700th dictionary word!" plus how long the last hundred took.
# - Every 500th word (2,000, 2,500, ...): the reply is a gold celebration IMAGE instead (no text),
#   with the same line, the word's definition, and the same stats.
#
# "How long since the last milestone" comes from the website's stats.json (cumulative_series: the
# dictionary's size on each day), so it's counted in whole days, Central time.
#
# FILE DEPENDENCIES:
# - src/main.py: calls milestone_message() after a new word is added.
# - src/discord_commands.py: !testmilestone uses the same function to preview both kinds.

import textwrap
from datetime import datetime
from io import BytesIO
from typing import Optional, Tuple

import discord
import pytz
import requests

from .config import logger

MILESTONE_STEP = 100
BIG_MILESTONE_STEP = 500
STATS_URL = "https://chadduffenshmoogle.github.io/dictionary-versions/stats.json"
CENTRAL = pytz.timezone("America/Chicago")


def is_milestone(total: int) -> bool:
    return total > 0 and total % MILESTONE_STEP == 0


def ordinal(n: int) -> str:
    """1,700 -> 1,700th; 2,001 -> 2,001st; 2,012 -> 2,012th."""
    if 10 <= n % 100 <= 20:
        return f"{n:,}th"
    return f"{n:,}" + {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")


def _day_reached(total: int):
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


def _pace(total: int) -> str:
    """'Took 41 days since 1,600 · about 2.4 words a day', or '' if that date is unknown."""
    previous = total - MILESTONE_STEP
    since = _day_reached(previous) if previous > 0 else None
    if not since:
        return ""
    days = max(1, (datetime.now(CENTRAL).date() - since).days)
    return f"Took {days:,} day{'s' if days != 1 else ''} since {previous:,} · about {MILESTONE_STEP / days:.1f} words a day"


def _font(size: int, bold: bool = False):
    """DejaVu Sans, which comes with matplotlib (already installed for the chart commands)."""
    from matplotlib import font_manager
    from PIL import ImageFont
    path = font_manager.findfont(font_manager.FontProperties(family="DejaVu Sans", weight="bold" if bold else "normal"))
    return ImageFont.truetype(path, size)


def _celebration_image(total: int, term: str, pos: str, definition: str, pace: str) -> discord.File:
    """A 1200 x 675 gold card: the milestone number, '<word> is the 2,000th dictionary word',
    the definition, and the pace stats. Returned ready to attach to a Discord message."""
    from PIL import Image, ImageDraw
    W, H, pad = 1200, 675, 70
    img = Image.new("RGB", (W, H), (24, 20, 8))
    d = ImageDraw.Draw(img)
    gold, light, soft = (241, 196, 15), (255, 248, 225), (230, 210, 150)
    d.rectangle([18, 18, W - 18, H - 18], outline=gold, width=8)

    def fit(text, size, bold, max_w):
        f = _font(size, bold)
        while d.textlength(text, font=f) > max_w and size > 22:
            size -= 2
            f = _font(size, bold)
        return f

    y = 60
    title = f"{total:,} WORDS!"
    f = fit(title, 110, True, W - 2 * pad)
    d.text((W / 2, y), title, font=f, fill=gold, anchor="ma")
    y += f.size + 30

    line = f"{term} is the {ordinal(total)} dictionary word"
    f = fit(line, 46, True, W - 2 * pad)
    d.text((W / 2, y), line, font=f, fill=light, anchor="ma")
    y += f.size + 30

    f = _font(32)
    shown = (f"({pos}) " if pos else "") + definition
    lines = textwrap.wrap(shown, width=58)[:4]
    if len(textwrap.wrap(shown, width=58)) > 4:
        lines[-1] = lines[-1][:55].rstrip() + "..."
    for ln in lines:
        d.text((W / 2, y), ln, font=f, fill=soft, anchor="ma")
        y += f.size + 10

    f = _font(30, True)
    bottom = (pace + "  ·  " if pace else "") + f"Next stop: {total + MILESTONE_STEP:,}"
    f = fit(bottom, 30, True, W - 2 * pad)
    d.text((W / 2, H - 70), bottom, font=f, fill=gold, anchor="ms")

    buf = BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return discord.File(buf, filename=f"{total}-words.png")


def milestone_message(total: int, term: str, pos: str, definition: str) -> Tuple[Optional[str], Optional[discord.File]]:
    """What to reply with when the dictionary reaches `total` words: (text, None) for a normal
    milestone, (None, image) for every 500th, or (None, None) if `total` isn't a milestone."""
    if not is_milestone(total):
        return None, None
    pace = _pace(total)
    if total % BIG_MILESTONE_STEP == 0:
        return None, _celebration_image(total, term, pos, definition, pace)
    text = f"🎉 **{term}** is the **{ordinal(total)}** dictionary word!\n" + \
           (pace + " · " if pace else "") + f"next stop: {total + MILESTONE_STEP:,}"
    return text, None
