# src/autozoog.py
# Makes a new English autozoog on the spot, for the hidden !autozoog command.
# Related files (what this file needs for certain things):
# - dictionary-versions/178,691 Scrabble Legal Words.txt: the real words it learns spelling from (downloaded once, then remembered until the bot restarts).
# - dictionary-versions/scripts/generate_stats.py (predict_english_word): makes the website card's English autozoog with the same rules. If the rules change there, change them here too.
# - src/discord_commands.py: the !autozoog command. src/dictionary_manager.py: save_english_autozoog adds the word to the Zoogliography.

import random
import re
import requests
from .config import GITHUB_OWNER, GITHUB_REPO, GITHUB_BRANCH

WORDS_URL = (f"https://raw.githubusercontent.com/{GITHUB_OWNER}/{GITHUB_REPO}/{GITHUB_BRANCH}/"
             + requests.utils.quote("178,691 Scrabble Legal Words.txt"))
MEMORY = 4  # how many letters back it looks when picking the next letter

_real_text = None  # every real word, lowercase, as one text with a line break around each word


def _load_real_words() -> str:
    # One long text instead of a big table, because the bot's server has little memory
    global _real_text
    if _real_text is None:
        response = requests.get(WORDS_URL, timeout=30)
        response.raise_for_status()
        _real_text = "\n" + "\n".join(response.text.lower().split()) + "\n"
    return _real_text


def _plain(s: str) -> str:
    """Lowercase, without spaces or punctuation."""
    return re.sub(r"[\W_]+", "", s.lower())


def _edit_distance(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        row = [i]
        for j, cb in enumerate(b, 1):
            row.append(min(prev[j] + 1, row[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = row
    return prev[-1]


def _too_similar(w: str, e: str) -> bool:
    """Same rule as the website: the same word, one inside the other (5+ letters), or about a quarter of the letters apart."""
    if w == e or (len(w) >= 5 and len(e) >= 5 and (w in e or e in w)):
        return True
    limit = max(1, int(0.25 * max(len(w), len(e))))
    return abs(len(w) - len(e)) <= limit and _edit_distance(w, e) <= limit


def _near_real_word(w: str, text: str) -> bool:
    """True if w is a real word, part of one, has a real word of 5+ letters inside it, or is one letter away from one."""
    if w in text:
        return True
    if any(f"\n{w[i:j]}\n" in text for i in range(len(w)) for j in range(i + 5, len(w) + 1)):
        return True
    one_off = [w[:i] + "[a-z]?" + w[i + 1:] for i in range(len(w))]      # one letter changed or removed
    one_off += [w[:i] + "[a-z]" + w[i:] for i in range(len(w) + 1)]      # one letter added
    return re.search(r"\n(?:" + "|".join(one_off) + r")(?=\n)", text) is not None


def make_english_autozoog(existing) -> str:
    """Returns a new made-up word that looks like real English, or "" if none was found.
    `existing` = every word it must stay clear of (the dictionary and the whole Zoogliography)."""
    text = _load_real_words()
    taken = {_plain(t) for t in existing} - {""}
    for _ in range(300):
        word = ""
        while len(word) < 24:
            # Find every place the last few letters appear in real words, and copy the letter after a random one.
            # A line break as the next "letter" means the word ends here.
            before = word[-MEMORY:] if len(word) >= MEMORY else "\n" + word
            letter = random.choice(re.findall(re.escape(before) + r"(?=(.))", text, re.DOTALL))
            if letter == "\n":
                break
            word += letter
        if not 4 <= len(word) < 24 or _near_real_word(word, text):
            continue
        if not any(_too_similar(word, e) for e in taken):
            return word
    return ""


def autozoog_chain(word: str) -> str:
    """One line showing where the word's letters came from, in the same Discord style as the website's Copy button:
    one real word for each group of letters (the first A to Z), joined with plus signs.
    __underlined__ = the letters that matched, **bold** = the new letters taken from that word."""
    text = _load_real_words()
    pieces = []  # each is [first letter, last letter, places in the text where the last letter matches]
    for p in range(len(word)):
        run = word[p - MEMORY:p + 1] if p >= MEMORY else "\n" + word[:p + 1]
        places = {m.start() + len(run) - 1 for m in re.finditer(f"(?={re.escape(run)})", text)}
        # Same piece as long as at least one real word supplies the letters side by side
        carried_on = {i for i in places if i - 1 in pieces[-1][2]} if pieces else set()
        if carried_on:
            pieces[-1][1:] = [p, carried_on]
        else:
            pieces.append([p, p, places])

    sources = []
    for first, last, places in pieces:
        shared = min(MEMORY, first)  # letters that overlap the piece before
        marked = f"__{word[first - shared:first]}**{word[first:last + 1]}**__"
        end = min(places) + 1
        start = end - (last + 1 - first + shared)
        before = text[text.rfind("\n", 0, start) + 1:start]
        after = text[end:text.find("\n", end)]
        sources.append(before + marked + after)
    return " + ".join(sources)
