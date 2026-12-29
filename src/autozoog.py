# src/autozoog.py
# Makes a new autozoog on the spot (Unicyclist, English or zoog), for the hidden !autozoog command.
# Related files (what this file needs for certain things):
# - dictionary-versions/178,691 Scrabble Legal Words.txt: the real words it learns spelling from (downloaded once, then remembered until the bot restarts).
# - dictionary-versions/scripts/generate_stats.py (predict_english_word and predict_next_word): makes the website card's autozoogs with the same rules. If the rules change there, change them here too.
# - src/discord_commands.py: the !autozoog command. src/dictionary_manager.py: save_autozoog adds the word to the Zoogliography.

import random
import re
import time
import requests
from .config import GITHUB_OWNER, GITHUB_REPO, GITHUB_BRANCH

WORDS_URL = (f"https://raw.githubusercontent.com/{GITHUB_OWNER}/{GITHUB_REPO}/{GITHUB_BRANCH}/"
             + requests.utils.quote("178,691 Scrabble Legal Words.txt"))
MEMORY = 4  # how many letters back it looks when picking the next letter, unless the command asks for another number
KINDS = ("unicyclist", "english", "zoog")   # where the spelling comes from: the dictionary, the Scrabble list, or other zoogs (metazoogs)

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


def _near_real_word(w: str, text: str, custom: str = "", length: int = None, memory: int = MEMORY) -> bool:
    """True if w is a real word, part of one, has a real word of 5+ letters inside it, or is one letter away from one.
    Real words that come from the custom letters are allowed, since the person asked for them.
    The rule is looser for lengths where it would reject almost everything (only if a length was asked for):
    4-5 letters (or up to one more than the memory) just can't be a real word, and 16+ letters may have real words of up to 7 letters inside."""
    if length and length <= max(5, memory + 1):
        return f"\n{w}\n" in text
    if w in text:
        return True
    smallest = 8 if length and length >= 16 else 5
    inside = {w[i:j] for i in range(len(w)) for j in range(i + smallest, len(w) + 1)}
    if any(f"\n{part}\n" in text for part in inside if part not in custom):
        return True
    one_off = [w[:i] + "[a-z]?" + w[i + 1:] for i in range(len(w))]      # one letter changed or removed
    one_off += [w[:i] + "[a-z]" + w[i:] for i in range(len(w) + 1)]      # one letter added
    return any(real != custom for real in re.findall(r"\n(" + "|".join(one_off) + r")(?=\n)", text))


def _letters_after(so_far: str, text: str, memory: int) -> list:
    """Finds every place the last few letters appear in real words, and lists the letter after each one, so picking
    one at random copies real spelling. A line break as the "letter" means the word ends here.
    If the letters never appear, it looks at fewer. With a memory of 0 it ignores the letters so far and just
    draws from all real words, so common letters come up more."""
    if memory == 0:
        return random.choices(text, k=300)
    for size in range(min(memory, len(so_far)), 0, -1):
        found = re.findall(re.escape(so_far[-size:]) + r"(?=(.))", text, re.DOTALL)
        if found:
            return found
    return ["\n"]


def _letters_before(so_far: str, text: str, memory: int) -> list:
    """Same as _letters_after, but backwards: the letters before the first few letters."""
    if memory == 0:
        return random.choices(text, k=300)
    for size in range(min(memory, len(so_far)), 0, -1):
        found = re.findall(r"(.)(?=" + re.escape(so_far[:size]) + ")", text, re.DOTALL)
        if found:
            return found
    return ["\n"]


def _grow(word: str, options, add, text: str, count, memory: int) -> str:
    """Adds letters to one side of the word until it ends there. With a count, it adds exactly that many
    letters and then ends. Returns "" if that isn't possible this time."""
    added = 0
    while len(word) < 26:
        found = options(word, text, memory)
        if count is not None:
            # skip early endings, and only accept an ending once enough letters are in
            found = [c for c in found if (c == "\n") == (added == count)]
            if not found:
                return ""
        letter = random.choice(found)
        word = add(word, letter)
        if letter == "\n":
            return word
        added += 1
    return ""


def dictionary_text(spellings) -> str:
    """The dictionary's words as one text, for Unicyclist autozoogs (or the zoogs, for metazoogs; capitals and spaces are kept, like on the website)."""
    return "\n" + "\n".join(spellings) + "\n"


def _random_run(text: str, size: int) -> str:
    """A few letters in a row from anywhere inside a random entry."""
    for _ in range(1000):
        start = random.randrange(max(1, len(text) - size))
        if "\n" not in text[start:start + size]:
            return text[start:start + size]
    return ""   # every entry is shorter than that


def make_autozoog(existing, custom: str = "", length: int = None, memory: int = MEMORY, entries_text: str = None) -> str:
    """Returns a new made-up word, or "" if none was found in about 20 seconds. It learns spelling from the Scrabble
    list (English), or from `entries_text` if given (see dictionary_text; Unicyclist and zoog).
    `existing` = every word it must stay clear of (the dictionary and the whole Zoogliography).
    `custom` = lowercase letters the word must include, anywhere in it (optional).
    `length` = exactly how many letters the word must have (optional).
    `memory` = how many letters back it looks. Lower is stranger, higher is closer to real words."""
    text = entries_text or _load_real_words()
    taken = {t for t in map(_plain, existing) if t and t not in custom}
    give_up = time.monotonic() + 20
    while time.monotonic() < give_up:
        # The line breaks mark the start and end of the word. Without custom letters it grows from the start.
        # With them, it grows to the right until the word ends, then to the left until the word starts.
        # Unicyclist words start with letters from anywhere inside an entry, like on the website.
        start = custom
        if entries_text and not custom:
            start = _random_run(text, min(memory, length - 1 if length else memory))
        right = left = None
        if length:
            left = random.randint(0, length - len(custom)) if custom else 0
            right = length - len(start) - left
        word = _grow(start if start or entries_text else "\n", _letters_after, lambda w, c: w + c, text, right, memory)
        if word and custom:
            word = _grow(word, _letters_before, lambda w, c: c + w, text, left, memory)
        word = word.strip()
        if not 4 <= len(word) < 24 or word == custom or (length and len(word) != length):
            continue
        if entries_text:
            if " / " in word or word.startswith("---"):   # these mean something else in the Zoogliography
                continue
        elif _near_real_word(word, text, custom, length, memory):
            continue
        if not any(_too_similar(word, e) for e in taken):
            return word
    return ""


def show(s: str) -> str:
    """Stops symbols in a word from being read as Discord formatting."""
    return re.sub(r"([*_~`|\\>])", r"\\\1", s)


def autozoog_chain(word: str, custom: str = "", memory: int = MEMORY, entries_text: str = None) -> str:
    """One line showing where the word's letters came from, in the same Discord style as the website's Copy button:
    one real word for each group of letters (the first A to Z), joined with plus signs.
    __underlined__ = the letters that matched, **bold** = the new letters taken from that word.
    [x] = a custom letter that no real word has next to those letters.
    If the custom letters are a real word themselves, that word is only shown when no other word has the letters."""
    text = entries_text or _load_real_words()
    at = text.find(f"\n{custom}\n") if custom else -1
    custom_places = set(range(at + 1, at + 1 + len(custom))) if at != -1 else set()
    pieces = []  # each is [first letter, last letter, places in the text where the last letter matches, letters shared with the piece before]
    for p in range(len(word)):
        # Longest match first. Near the start of the word, a real word that starts the same way is best.
        tries = [("\n" + word[:p + 1], p)] if p < memory else []
        tries += [(word[p - size:p + 1], size) for size in range(min(memory, p), 0, -1)]
        if memory == 0:
            tries = [(word[p], 0)]   # no overlap: any real word with this letter counts
        places, shared = set(), 0
        for run, size in tries:
            places = {m.start() + len(run) - 1 for m in re.finditer(f"(?={re.escape(run)})", text)}
            if places:
                places = places - custom_places or places   # keep the custom word itself only if it's all there is
                shared = size
                break
        # Same piece as long as at least one real word supplies the letters side by side
        carried_on = {i for i in places if i - 1 in pieces[-1][2]} if pieces else set()
        if carried_on:
            pieces[-1][1:3] = [p, carried_on]
        else:
            pieces.append([p, p, places, shared])

    sources = []
    for first, last, places, shared in pieces:
        if not places:
            sources.append(f"[{show(word[first])}]")
            continue
        marked = f"__{show(word[first - shared:first])}**{show(word[first:last + 1])}**__"
        end = min(places) + 1
        start = end - (last + 1 - first + shared)
        before = text[text.rfind("\n", 0, start) + 1:start]
        after = text[end:text.find("\n", end)]
        # Shorten very long entries, so the message stays small
        before = "\u2026" + before[-20:] if len(before) > 20 else before
        after = after[:20] + "\u2026" if len(after) > 20 else after
        sources.append(show(before) + marked + show(after))
    return " + ".join(sources)
