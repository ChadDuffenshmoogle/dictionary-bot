# Milestone celebrations: when a new word makes the dictionary hit a round number.
#
# - Every 100th word (1,700, 1,800, ...): the bot replies to that word's message with a short text,
#   a heading "🎉 *word* is the 1,700th Unicyclist Dictionary entry!" plus how long the last hundred took.
# - Every 500th word (2,000, 2,500, ...): the reply is a shiny gold celebration IMAGE instead (no text):
#   the word, "is the", a huge "2000th", "Unicyclist Dictionary entry!", and the same stats, with a
#   little confetti. Font: Playfair Display (src/fonts, OFL license).
# - Every 25th day in a row with a new word: the bot replies to that day's first word with the streak's stats.
#
# "How long since the last milestone" comes from the website's stats.json (cumulative_series: the
# dictionary's size on each day), so it's counted in whole days, Central time.
#
# FILE DEPENDENCIES:
# - src/main.py: calls milestone_message() and streak_message() after a new word is added.
# - src/discord_commands.py: !testmilestone uses the same functions to preview all three.

import os
from datetime import datetime, timedelta
from io import BytesIO
from typing import Optional, Tuple

import discord
import pytz
import requests

from .config import logger

MILESTONE_STEP = 100
BIG_MILESTONE_STEP = 500
STATS_URL = "https://cyclexicon.is-cool.dev/stats.json"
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


def _pace_parts(total: int):
    """('Took 41 days since 1,600', 'about 2.4 words a day'), or None if that date is unknown."""
    previous = total - MILESTONE_STEP
    since = _day_reached(previous) if previous > 0 else None
    if not since:
        return None
    days = max(1, (datetime.now(CENTRAL).date() - since).days)
    return f"Took {days:,} day{'s' if days != 1 else ''} since {previous:,}", f"about {MILESTONE_STEP / days:.1f} words a day"


FONT_DIR = os.path.join(os.path.dirname(__file__), "fonts")


def _font(size: int, weight: int = 400, italic: bool = False):
    """Playfair Display (a fancy serif, OFL license, stored in src/fonts) at a size and weight (400-900)."""
    from PIL import ImageFont
    name = "PlayfairDisplay-Italic-wght.ttf" if italic else "PlayfairDisplay-wght.ttf"
    f = ImageFont.truetype(os.path.join(FONT_DIR, name), size)
    try:
        f.set_variation_by_axes([weight])
    except Exception:
        pass
    return f


def _gold_gradient(w: int, h: int):
    """A shiny vertical gold gradient: bright highlight near the top, deep gold in the middle, light again at the bottom."""
    from PIL import Image
    stops = [(0.0, (255, 246, 196)), (0.35, (247, 205, 70)), (0.6, (184, 134, 11)), (0.85, (240, 196, 80)), (1.0, (255, 236, 160))]
    grad = Image.new("RGB", (1, h))
    for y in range(h):
        t = y / max(1, h - 1)
        for (t0, c0), (t1, c1) in zip(stops, stops[1:]):
            if t0 <= t <= t1:
                k = (t - t0) / (t1 - t0)
                grad.putpixel((0, y), tuple(int(a + (b - a) * k) for a, b in zip(c0, c1)))
                break
    return grad.resize((w, h))


def _celebration_image(total: int, term: str, pace_lines: list) -> discord.File:
    """A 1080 x 1080 shiny gold card for every 500th word:
        <word>            (medium, italic)
        is the            (small)
        2000th            (huge, gold gradient)
        Unicyclist Dictionary entry!   (medium)
        Took N days since 1,900 / about X words a day / next stop: 2,100   (small)
    on a dark background with a gold frame and a little confetti around the edges."""
    import math
    import random
    from PIL import Image, ImageDraw, ImageFilter
    W = H = 1080
    # dark background, slightly lighter in the middle
    glow = Image.radial_gradient("L").resize((W, H)).point(lambda v: 255 - v)
    img = Image.composite(Image.new("RGB", (W, H), (48, 36, 12)), Image.new("RGB", (W, H), (12, 9, 4)), glow)

    # subtle confetti, kept to the edges so it never covers the text
    rnd = random.Random(total)
    confetti = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    cd = ImageDraw.Draw(confetti)
    colors = [(247, 205, 70), (255, 240, 190), (204, 0, 0), (184, 134, 11)]
    for _ in range(90):
        x, y = rnd.uniform(40, W - 40), rnd.uniform(40, H - 40)
        if 170 < x < W - 170 and 120 < y < H - 120:
            continue
        r, a = rnd.uniform(5, 11), rnd.uniform(0, 3.14)
        pts = [(x + r * math.cos(a + k * math.pi / 2) * (1.8 if k % 2 == 0 else 0.7),
                y + r * math.sin(a + k * math.pi / 2) * (1.8 if k % 2 == 0 else 0.7)) for k in range(4)]
        cd.polygon(pts, fill=colors[rnd.randrange(len(colors))] + (rnd.randint(70, 150),))
    img = Image.alpha_composite(img.convert("RGBA"), confetti)

    # double gold frame
    frame = Image.new("L", (W, H), 0)
    fd = ImageDraw.Draw(frame)
    fd.rectangle([22, 22, W - 23, H - 23], outline=255, width=7)
    fd.rectangle([40, 40, W - 41, H - 41], outline=255, width=2)
    img.paste(_gold_gradient(W, H), (0, 0), frame)

    d = ImageDraw.Draw(img)
    feat = {}  # the font files in src/fonts were edited so digits are normal "lining" numbers (2000, not "2ooo")

    def fit(text, size, weight, italic, max_w):
        f = _font(size, weight, italic)
        while d.textlength(text, font=f, **feat) > max_w and size > 20:
            size -= 4
            f = _font(size, weight, italic)
        return f

    def gold_text(text, font, cy):
        """Draws text centered at height cy, filled with the shiny gold gradient, with a soft shadow."""
        box = d.textbbox((W / 2, cy), text, font=font, anchor="mm", **feat)
        mask = Image.new("L", (W, H), 0)
        ImageDraw.Draw(mask).text((W / 2, cy), text, font=font, fill=255, anchor="mm", **feat)
        shadow = mask.filter(ImageFilter.GaussianBlur(8)).point(lambda v: v * 0.7)
        img.paste((0, 0, 0), (0, 6), shadow)
        grad = _gold_gradient(W, max(1, box[3] - box[1] + 20))
        layer = Image.new("RGB", (W, H))
        layer.paste(grad, (0, box[1] - 10))
        img.paste(layer, (0, 0), mask)

    cream, soft = (255, 246, 220), (226, 206, 150)

    # The word: one line if it fits at a good size, otherwise split over two (or three) balanced lines,
    # shrinking only as much as needed. Short words get bigger text.
    max_w = W - 240
    size = 96 if len(term) <= 8 else 80
    def split(n):
        words = term.split()
        if n == 1 or len(words) < n:
            return [term] if n == 1 else None
        best = None
        import itertools
        for cuts in itertools.combinations(range(1, len(words)), n - 1):
            parts = [" ".join(words[a:b]) for a, b in zip((0,) + cuts, cuts + (len(words),))]
            widest = max(len(x) for x in parts)
            if best is None or widest < best[0]:
                best = (widest, parts)
        return best[1]
    word_lines, word_font = [term], _font(size, 600, True)
    for lines_n in (1, 2, 3):
        lines = split(lines_n)
        if not lines:
            continue
        f = _font(size, 600, True)
        if max(d.textlength(x, font=f) for x in lines) <= max_w:
            word_lines, word_font = lines, f
            break
    else:
        word_lines = split(2) or [term]
        word_font = fit(max(word_lines, key=len), size, 600, True, max_w)
    word_h = word_font.size * 1.18

    big = f"{total}" + ({1: "st", 2: "nd", 3: "rd"}.get(total % 10, "th") if not 10 <= total % 100 <= 20 else "th")
    big_font = fit(big, 250, 900, False, W - 160)
    entry_font = fit("Unicyclist Dictionary entry!", 64, 700, False, W - 200)

    # stack every piece (height of its row, then gap after it) and center the whole stack vertically
    gap_word = 14
    rows = [("word", word_h * len(word_lines), gap_word), ("isthe", 44, 20), ("big", 230, 10),
            ("entry", 80, 46)] + [("pace", 48, 0)] * len(pace_lines)
    total_h = sum(h + g for _, h, g in rows)
    y = round((H - total_h) / 2)
    pace_i = 0
    for kind, h, g in rows:
        cy = round(y + h / 2)
        if kind == "word":
            for i, line in enumerate(word_lines):
                d.text((W / 2, y + word_h * (i + 0.5)), line, font=word_font, fill=cream, anchor="mm")
        elif kind == "isthe":
            d.text((W / 2, cy), "is the", font=_font(38, 400, True), fill=soft, anchor="mm")
        elif kind == "big":
            gold_text(big, big_font, cy)
        elif kind == "entry":
            gold_text("Unicyclist Dictionary entry!", entry_font, cy)
        else:
            d.text((W / 2, cy), pace_lines[pace_i], font=_font(34, 400, False), fill=soft, anchor="mm")
            pace_i += 1
        y += h + g

    buf = BytesIO()
    img.convert("RGB").save(buf, format="PNG")
    buf.seek(0)
    return discord.File(buf, filename=f"{total}-words.png")


def milestone_message(total: int, term: str, pace_from: Optional[int] = None) -> Tuple[Optional[str], Optional[discord.File]]:
    """What to reply with when the dictionary reaches `total` words: (text, None) for a normal
    milestone, (None, image) for every 500th, or (None, None) if `total` isn't a milestone.
    pace_from: use the pace of a different (already reached) milestone; !testmilestone uses this,
    because a pretend milestone in the future has no real pace yet."""
    if not is_milestone(total):
        return None, None
    parts = _pace_parts(pace_from or total)
    next_stop = f"next stop: {total + MILESTONE_STEP:,}"
    if total % BIG_MILESTONE_STEP == 0:
        return None, _celebration_image(total, term, list(parts or []) + [next_stop])
    text = f"## 🎉 *{term}* is the {ordinal(total)} Unicyclist Dictionary entry!\n" + \
           (" · ".join(parts) + " · " if parts else "") + next_stop
    return text, None


STREAK_STEP = 25   # days


def _longest_streak(dates) -> int:
    """The most days in a row among dates like "2026-12-29"."""
    best = run = 0
    previous = None
    for day in sorted(datetime.strptime(d, "%Y-%m-%d").date() for d in dates):
        run = run + 1 if previous and day - previous == timedelta(days=1) else 1
        best, previous = max(best, run), day
    return best


def streak_message(term: str, word_counts: dict, last_day, preview: bool = False) -> Optional[str]:
    """What to reply with when `term` brings the word streak to 25, 50, 75... days, or None on any other day.
    word_counts = how many words were added each day, like {"2026-12-29": 9}; last_day = the day `term` was added.
    preview: write it for a streak of any length (for !testmilestone)."""
    days, day = [], last_day   # the days of this streak, newest first
    while word_counts.get(str(day)):
        days.append(day)
        day -= timedelta(days=1)
    length = len(days)
    if not length or (length % STREAK_STEP and not preview):
        return None

    def date(d):
        return f"{d:%B} {d.day}" + (f", {d.year}" if length > 365 else "")

    words = sum(word_counts[str(d)] for d in days)
    busiest = max(days, key=lambda d: word_counts[str(d)])
    most = word_counts[str(busiest)]
    record = _longest_streak(d for d in word_counts if d < str(days[-1]))   # the longest one before this streak
    parts = [
        f"{words:,} words since {date(days[-1])}",
        f"about {words / length:.1f} words a day",
        f"busiest day: {date(busiest)} ({most} word{'s' if most != 1 else ''})",
        "longest streak ever" if length > record else f"record: {record:,} days",
        f"next stop: {(length // STREAK_STEP + 1) * STREAK_STEP:,} days",
    ]
    return f"## 🔥 *{term}* brings the word streak to {length:,} days!\n" + " · ".join(parts)
