# src/dictionary_parser.py
# Parses and formats dictionary entries: reads the dictionary file, turns Discord messages into entries, and writes entries back out.
# Related files (what this file needs for certain things):
# - src/config.py: ENTRY_PATTERN (the pattern that recognizes a "term (pos) - definition" line).
# - src/main.py: calls parse_message_as_entry when someone posts a new word in Discord.
# - src/discord_commands.py: calls count_dictionary_entries for !stats and related commands.
# - src/dictionary_manager.py: likely uses DictionaryEntry, format_entry, and the term helpers to add and look up entries (not verified).
import re
from difflib import SequenceMatcher
from typing import List, Optional, Dict
from .config import ENTRY_PATTERN

DIVIDER = "-" * 45
PROPER_MARK = "-----DICTIONARY PROPER-----"

# Lines that belong to an entry but are not its "term (pos) - definition" line.
# Etymology can be written as Etymology:, Etymol:, Etym:, Ety: (a period instead of or before the colon also works, like "Ety." or "Etym.:").
ETY_LINE = r'^(?:etymology|etymol|etym|ety)(?:\.\s*:?|\s*:)\s*(.*)$'
META_PREFIXES = ('etymology:', 'etymol:', 'etymol.', 'etym:', 'etym.', 'ety:', 'ety.', 'ex:', 'example:', 'examples:', 'derived terms:',
                 'notes:', 'pronunciation:', 'pron:', 'pr:', 'synonym:', 'synonyms:', 'antonym:',
                 'antonyms:', 'see also:', '- ')

# Lines that list related words. Each one can be typed many ways but is saved under one standard name.
# After the name goes a colon, a period, or a dash ("Syn: x", "Syn. x", "Syn - x").
RELATED_NAMES = {
    'Synonyms': r'synonyms?|synon|syns?',
    'Antonyms': r'antonyms?|anton|ants?|opps?',
    'Derived Terms': r'derived[ -](?:terms?|words?|forms?)|derivatives?|derivs?|der|der\.?[ -]terms?|dts?',
    'See Also': r'see[ -]also|s\.?a|cf|cross[ -]?references?|cross[ -]?refs?|x[ -]?refs?|related[ -](?:terms?|words?|entries)',
}
# Everyday words that only count when a colon comes right after them ("Opposite: x").
RELATED_COLON_ONLY = {
    'Synonyms': r'same as|same|aka|a\.k\.a\.?',
    'Antonyms': r'opposites?(?: of)?',
    'Derived Terms': r'derived',
    'See Also': r'see|compare|related(?: to)?',
}


def read_related_line(line: str):
    """("Synonyms", "x, y") for a line like "Syn: x, y", or None if the line isn't a list of related words."""
    text = re.sub(r'^-\s+', '', line.strip())
    for label in RELATED_NAMES:
        m = (re.match(rf'^(?:{RELATED_NAMES[label]})(?:\s*\.?\s*:|\.(?=\s|$)|\s+[-\u2013\u2014](?=\s))\s*(.*)$', text, re.IGNORECASE)
             or re.match(rf'^(?:{RELATED_COLON_ONLY[label]})\s*:\s*(.*)$', text, re.IGNORECASE))
        if m:
            return label, m.group(1).strip()
    m = re.match(r'^(?:see also|cf)\s+([^\s(].*)$', text, re.IGNORECASE)   # "See also flarm" with nothing in between
    return ('See Also', m.group(1).strip()) if m else None


def sort_key_ignore_punct(s: str) -> str:
    """Strips leading punctuation, handles articles, returns lowercase remaining string for sorting."""
    term = s.split(' (')[0] if ' (' in s else s
    term = re.sub(r"^[\W_]+", "", term)   # drop any leading symbols (', ", -, *, ...) so they sort by their first letter
    if term.lower().startswith('the '):
        term = re.sub(r"^[\W_]+", "", term[4:]) + ', the'   # strip again so "the 'thsma" sorts under T, not #
    # Punctuation anywhere in the word is ignored (p'pmpic sorts as ppmpic); spaces still count.
    return re.sub(r"[^\w ]|_", "", term).lower()


def _is_meta_line(line: str) -> bool:
    low = line.strip().lower()
    return low.startswith(META_PREFIXES) or bool(re.match(r'^\d+\.\s', low))


def _one_line(text: str) -> str:
    return re.sub(r'\s+', ' ', text or '').strip()


# Different ways to type the same part of speech -> the one label that gets saved.
# Periods, spaces, and capital letters don't matter here ("Adj", "adj." and "a." all become "adj.").
# Labels that aren't in this list are saved exactly as typed.
# Note: "idiom" is saved as "expr." on purpose. An idiom is one kind of expression (its meaning isn't literal),
# so that small difference is lost when saving. To keep "idiom" as its own label, delete 'idiom': 'expr.' below.
POS_LABELS = {
    'n': 'n.', 'noun': 'n.',
    'pn': 'p.n.', 'propn': 'p.n.', 'propernoun': 'p.n.',
    'v': 'v.', 'verb': 'v.',
    'a': 'adj.', 'adj': 'adj.', 'adjective': 'adj.',
    'adv': 'adv.', 'adverb': 'adv.',
    'expr': 'expr.', 'exp': 'expr.', 'expression': 'expr.', 'idiom': 'expr.',
    'inter': 'inter.', 'int': 'inter.', 'interj': 'inter.', 'interjection': 'inter.',
    'acr': 'acr.', 'acro': 'acr.', 'acronym': 'acr.',
    'abbr': 'abbr.', 'abbreviation': 'abbr.',
    'ono': 'ono.', 'onomatopoeia': 'ono.',
    'pron': 'pron.', 'pronoun': 'pron.',
    'prep': 'prep.', 'preposition': 'prep.',
    'conj': 'conjunction', 'conjunction': 'conjunction',
}


def standard_pos(pos: str) -> str:
    """Turns a typed label into the standard one. Handles combined labels too, like "Cyrilism, a" or "v + pron"."""
    parts = re.split(r'(\s*[,+/]\s*)', _one_line(pos))
    return ''.join(POS_LABELS.get(re.sub(r'[.\s]', '', x).lower(), x) for x in parts)


# ---------------------------------------------------------------------------
# On-disk format (written by the bot and by the wiki editor)
#
#   one pos, one sense, nothing extra  ->  term (n.) - definition
#   anything richer                    ->  a block between two 45-hyphen lines:
#       term (n.) - 1. first sense
#       - Example: sentence
#       2. second sense
#       term (v.) - definition of the next part of speech
#       Etymology: ...
#       Pronunciation: /.../
#       Synonyms: ...      (then Antonyms:, Derived Terms:, See Also:)
#
# `sections` is a list like:
#   [{"pos": "n.", "defs": [{"text": "...", "examples": ["...", "..."]}]}]
# ---------------------------------------------------------------------------
def format_entry(term: str, sections: List[Dict], etymology: Optional[str] = None,
                 pronunciation: Optional[str] = None, related: Optional[Dict[str, str]] = None,
                 other: Optional[List[str]] = None) -> str:
    """other = lines the bot doesn't understand (like "Notes: ..."), kept exactly as they are."""
    term = _one_line(term)
    secs = []
    for s in sections:
        defs = []
        for d in s.get("defs", []):
            if not _one_line(d.get("text", "")):
                continue
            exs = list(d.get("examples") or [])
            if d.get("example"):          # older single-example key
                exs.append(d["example"])
            defs.append({"text": _one_line(d["text"]),
                         "examples": [_one_line(x) for x in exs if _one_line(x)]})
        if defs:
            secs.append({"pos": standard_pos(s.get("pos", "")) or "n.", "defs": defs})
    etymology = _one_line(etymology or "")
    pron = _one_line(pronunciation or "")
    if pron and not (pron.startswith('/') and pron.endswith('/')):
        pron = f"/{pron.strip('/')}/"
    related = {label: _one_line((related or {}).get(label, "")) for label in RELATED_NAMES}

    if (len(secs) == 1 and len(secs[0]["defs"]) == 1
            and not secs[0]["defs"][0]["examples"] and not etymology and not pron
            and not any(related.values()) and not other):
        return f"{term} ({secs[0]['pos']}) - {secs[0]['defs'][0]['text']}"

    lines = [DIVIDER]
    for s in secs:
        numbered = len(s["defs"]) > 1
        for i, d in enumerate(s["defs"]):
            if i == 0:
                lines.append(f"{term} ({s['pos']}) - {'1. ' if numbered else ''}{d['text']}")
            else:
                lines.append(f"{i + 1}. {d['text']}")
            for ex in d["examples"]:
                lines.append(f"- Example: {ex}")
    if etymology:
        lines.append(f"Etymology: {etymology}")
    if pron:
        lines.append(f"Pronunciation: {pron}")
    lines += other or []
    for label, words in related.items():
        if words:
            lines.append(f"{label}: {words}")
    lines.append(DIVIDER)
    return "\n".join(lines)


class DictionaryEntry:
    """Represents a single dictionary entry."""
    def __init__(self, term: str, pos: str, definition: str, etymology: Optional[str] = None,
                 examples: Optional[List[str]] = None, raw_content: Optional[str] = None,
                 pronunciation: Optional[str] = None, additional_info: Optional[List[str]] = None,
                 derived_terms: Optional[str] = None, original_block: Optional[str] = None,
                 sections: Optional[List[Dict]] = None, related: Optional[Dict[str, str]] = None):
        self.term = term
        self.pos = pos
        self.definition = definition
        self.etymology = etymology
        self.examples = examples or []
        self.raw_content = raw_content
        self.pronunciation = pronunciation
        self.additional_info = additional_info or []
        self.derived_terms = derived_terms
        self.original_block = original_block
        self.related = related or {}
        self.sections = sections or [{"pos": pos, "defs": [{"text": definition, "examples": []}]}]

    def to_string(self) -> str:
        if self.original_block:
            return self.original_block
        return format_entry(self.term, self.sections, self.etymology, self.pronunciation, self.related)


def _clean_term(raw_term: str) -> str:
    # Pronunciations only come from a "Pron:" line, never from the word itself, so slashes in
    # the word ("nandorand / nororor / xnororxor", "and/or") are always kept as they are.
    term = re.sub(r'\[[^\]]+\]', '', raw_term)
    return re.sub(r'\s+', ' ', term).strip()   # no double spaces left where something was removed


def extract_term_from_line(line: str) -> Optional[str]:
    """Extract just the term name for sorting and duplicate checks."""
    line = line.strip()
    match = re.match(r'^([^(]+?)\s*(\([^)]*\))?\s*\(([^)]+)\)\s*-\s*(.+)$', line)
    if match:
        return _clean_term(match.group(1))
    if ' (' in line and ') - ' in line:
        parts = line.split(' (', 1)
        if len(parts) == 2:
            return _clean_term(parts[0])
    return None


def parse_dictionary_entries_conservative(content: str) -> List[DictionaryEntry]:
    """Read the dictionary line by line: one entry per distinct word, so a word
    with several parts of speech (several 'term (pos) - ...' lines) counts once."""
    entries: List[DictionaryEntry] = []
    if PROPER_MARK not in content:
        return entries
    body = content.split(PROPER_MARK, 1)[1]

    in_block = False
    block: List[str] = []

    def flush(block_lines):
        seen = set()
        for bl in block_lines:
            if not bl or _is_meta_line(bl) or not re.match(ENTRY_PATTERN, bl):
                continue
            term = extract_term_from_line(bl)
            if term and term.lower() not in seen:
                seen.add(term.lower())
                entries.append(DictionaryEntry(term=term, pos="n", definition="",
                                               original_block="\n".join(block_lines)))
        if not seen:
            entries.append(DictionaryEntry(term="UNKNOWN", pos="n", definition="",
                                           original_block="\n".join(block_lines)))

    for raw in body.split('\n'):
        line = raw.strip()
        if re.match(r'^-{20,}$', line):
            if in_block:
                flush(block)
                block, in_block = [], False
            else:
                in_block, block = True, []
            continue
        if in_block:
            block.append(line)
        elif line and not _is_meta_line(line) and re.match(ENTRY_PATTERN, line):
            term = extract_term_from_line(line)
            if term:
                entries.append(DictionaryEntry(term=term, pos="n", definition="", original_block=line))
    if in_block and block:
        flush(block)
    return entries


def count_dictionary_entries(content: str) -> int:
    return len(parse_dictionary_entries_conservative(content))


# ---------------------------------------------------------------------------
# Discord message syntax
#
#   word (n.) - first meaning                <- first line
#   + another meaning of the same part of speech      (or "2. another meaning")
#   Ex: an example sentence for the meaning just above it (use several Ex: lines for several examples)
#   "A quoted sentence" or *an italic sentence* on its own line also counts as an example
#   (v.) - a meaning as a different part of speech    (starts a new section)
#   Etymology: where the word came from (Etymol:, Etym:, Ety: work too)
#   Pron: /ipa/   (the ONLY way to give a pronunciation)
#   Syn: / Ant: / Derived: / See also:   related words (all accepted spellings are in RELATED_NAMES above)
#
# Plain "word (pos) - definition" still works exactly as before.
# ---------------------------------------------------------------------------
# A whole line in *italics* or _italics_ (not **bold**, and not just one italic word inside a line)
ITALIC_LINE = r'^([*_])(?![*_\s])((?:(?!\1).)*[^\s*_])\1$'


def _join_italics(lines: List[str]) -> List[str]:
    """Italics can run over several lines (like a dialogue). This puts those lines together as one line."""
    out: List[str] = []
    i = 0
    while i < len(lines):
        end = i
        if i > 0 and re.match(r'^(?:-\s*)?[*_](?![*_\s])', lines[i]):   # the first line is the word itself
            for j in range(i, len(lines)):
                if re.match(ITALIC_LINE, re.sub(r'^-\s*', '', " ".join(lines[i:j + 1]))):
                    end = j
                    break
        out.append(" ".join(lines[i:end + 1]))
        i = end + 1
    return out


def parse_message_as_entry(content: str) -> Optional[DictionaryEntry]:
    lines = _join_italics([l.strip() for l in content.replace('\r', '').split('\n') if l.strip()])
    term = None
    pronunciation = None
    etymology: List[str] = []
    related: Dict[str, str] = {}
    related_label = None
    sections: List[Dict] = []
    cur = None
    sense = None
    last = None

    for line in lines:
        m = re.match(ETY_LINE, line, re.IGNORECASE)
        if m:
            etymology.append(m.group(1).strip()); last = 'ety'; continue
        m = re.match(r'^(?:pronunciation|pron|pr):\s*(.*)$', line, re.IGNORECASE)   # Pr: works too
        if m:
            pronunciation = m.group(1).strip(); last = 'pron'; continue
        rel = read_related_line(line)
        if rel:
            related_label, words = rel
            related[related_label] = ", ".join(x for x in (related.get(related_label), words) if x)
            last = 'related'; continue
        m = re.match(r'^(?:-\s*)?(?:examples?|ex):\s*(.*)$', line, re.IGNORECASE)
        if m:
            if sense is not None:
                sense["examples"].append(m.group(1).strip())
                last = 'ex'
            continue

        if term is None:
            m = re.match(ENTRY_PATTERN, line)
            if not m:
                continue
            raw_term, pos, definition = m.groups()
            term = _clean_term(raw_term)
            cur = {"pos": pos.strip(), "defs": []}
            sense = {"text": definition.strip(), "examples": []}
            cur["defs"].append(sense); sections.append(cur); last = 'def'
            continue

        m = re.match(r'^\(([^()]+)\)\s*-\s*(.+)$', line)
        if m:
            cur = {"pos": m.group(1).strip(), "defs": []}
            sense = {"text": m.group(2).strip(), "examples": []}
            cur["defs"].append(sense); sections.append(cur); last = 'def'
            continue
        m = re.match(ENTRY_PATTERN, line)
        if m and _clean_term(m.group(1)).lower() == term.lower():
            cur = {"pos": m.group(2).strip(), "defs": []}
            sense = {"text": m.group(3).strip(), "examples": []}
            cur["defs"].append(sense); sections.append(cur); last = 'def'
            continue
        m = re.match(r'^(?:\+|\d+[.)])\s+(.+)$', line)
        if m and cur is not None:
            sense = {"text": m.group(1).strip(), "examples": []}
            cur["defs"].append(sense); last = 'def'
            continue

        # A quoted or italic sentence with no "Ex:" label is an example too, if the meaning above it has no example yet
        # (or if the line starts with "- "). It gets saved as "- Example: ..." like all the others.
        quoted = re.sub(r'^-\s*', '', line)
        italic = re.match(ITALIC_LINE, quoted)
        if italic and last in ('def', 'ex'):   # the * or _ around it isn't saved
            quoted = italic.group(2)
            line = "- " + quoted if line.startswith('-') else quoted
        if (sense is not None and last in ('def', 'ex')
                and (italic or re.match(r'^(?:["\u201c].|[\'\u2018].*[\'\u2019][.!?]?$)', quoted))
                and (not sense["examples"] or line.startswith('-'))):
            sense["examples"].append(quoted)
            last = 'ex'
            continue

        # Anything else continues whatever came just before it.
        if last == 'ety' and etymology:
            etymology[-1] += " " + line
        elif last == 'related':
            related[related_label] = (related[related_label] + " " + re.sub(r'^-\s+', '', line)).strip()
        elif last == 'ex' and sense is not None and sense["examples"]:
            sense["examples"][-1] += " " + line
        elif sense is not None:
            sense["text"] += " " + line

    if term is None or not sections:
        return None

    first = sections[0]["defs"][0]
    return DictionaryEntry(
        term=term, pos=sections[0]["pos"], definition=first["text"],
        etymology=_one_line(" ".join(etymology)) or None,
        pronunciation=pronunciation or None,
        sections=sections,
        related=related,
    )


# ---------------------------------------------------------------------------
# Editing the original message: keep what other people added
#
# Three versions of the word are compared:
#   before  = the message as it was before the edit (None if the bot no longer remembers it)
#   current = the entry in the dictionary now (may have additions from replies or fixes from the wiki)
#   new     = the message after the edit
# Whatever the poster changed wins. Whatever they didn't touch stays as it is in the dictionary now.
# If "before" isn't known, the new message wins and everything extra in the dictionary is kept.
# ---------------------------------------------------------------------------
def parse_stored_entry(lines: List[str]) -> Optional[Dict]:
    """Reads an entry as saved in the dictionary file. None if its layout is unusual."""
    out = {"term": None, "sections": [], "etymology": "", "pronunciation": "", "related": {}, "other": []}
    label_re = r'^(?:-\s*)?(etymology|pronunciation|synonyms?|antonyms?|derived terms?|see also)\s*:\s*(.*)$'
    names = {"sy": "Synonyms", "an": "Antonyms", "de": "Derived Terms", "se": "See Also"}
    sense, past_meanings = None, False
    for line in (l.strip() for l in lines):
        if not line or re.match(r'^-{20,}$', line):
            continue
        m = re.match(label_re, line, re.IGNORECASE)
        if m:
            key, value = m.group(1).lower(), m.group(2).strip()
            if key in ("etymology", "pronunciation"):
                out[key] = f"{out[key]} {value}".strip()
            else:
                label = names[key[:2]]
                out["related"][label] = ", ".join(x for x in (out["related"].get(label), value) if x)
            past_meanings = out["term"] is not None
            continue
        if past_meanings or re.match(r'^(?:-\s*)?notes\s*:', line, re.IGNORECASE):
            out["other"].append(line)
            continue
        m = re.match(r'^-\s*Example:\s*(.*)$', line, re.IGNORECASE)
        if m and sense is not None:
            sense["examples"].append(m.group(1).strip())
            continue
        m = re.match(r'^\d+\.\s+(.+)$', line)
        if m and out["sections"]:
            sense = {"text": m.group(1).strip(), "examples": []}
            out["sections"][-1]["defs"].append(sense)
            continue
        m = None if line.startswith('- ') else re.match(ENTRY_PATTERN, line)
        if not m or (out["term"] and _clean_term(m.group(1)).lower() != out["term"].lower()):
            return None
        out["term"] = out["term"] or _clean_term(m.group(1))
        sense = {"text": re.sub(r'^1\.\s+', '', m.group(3).strip()), "examples": []}
        out["sections"].append({"pos": m.group(2).strip(), "defs": [sense]})
    return out if out["term"] else None


def _same(a: str, b: str) -> bool:
    return _one_line(a).lower() == _one_line(b).lower()


def _pick(before: Optional[str], current: str, new: str) -> str:
    """One piece of text: the poster's version if they changed it, otherwise what the dictionary has now."""
    if before is None:
        return new or current
    return current if _one_line(before) == _one_line(new) else new


def _merge_list(before: Optional[List[str]], current: List[str], new: List[str], sentences: bool = False) -> List[str]:
    """Example sentences or related words: the poster's own list, then anything other people added."""
    def has(items, x):
        return any(_same(x, y) for y in items)
    if before is None:
        # an extra sentence that is nearly the same as a new one is the old wording of it, so it isn't kept twice
        def old_wording(c):
            return sentences and any(SequenceMatcher(None, c.lower(), n.lower()).ratio() > 0.8 for n in new)
        return new + [c for c in current if not has(new, c) and not old_wording(c)]
    kept = [n for n in new if has(current, n) or not has(before, n)]      # someone else removed or reworded it: leave it out
    return kept + [c for c in current if not has(before, c) and not has(kept, c)]


def _pair_up(left: List[Dict], right: List[Dict], key: str) -> Dict[int, int]:
    """Matches items of two lists: the same text first, then whatever is left over, in order."""
    pairs, free = {}, list(range(len(right)))
    for i, item in enumerate(left):
        j = next((j for j in free if _same(item[key], right[j][key])), None)
        if j is not None:
            pairs[i] = j
            free.remove(j)
    for i in range(len(left)):
        if i not in pairs and free:
            pairs[i] = free.pop(0)
    return pairs


def _merge_items(before: Optional[List[Dict]], current: List[Dict], new: List[Dict], key: str, merge_one) -> List[Dict]:
    """Merges a list of meanings, or a list of parts of speech."""
    out = []
    if before is None:
        pairs = _pair_up(new, current, key)
        for i, n in enumerate(new):
            out.append(merge_one(None, current[pairs[i]], n) if i in pairs else n)
        return out + [c for j, c in enumerate(current) if j not in pairs.values()]
    to_new, to_current = _pair_up(before, new, key), _pair_up(before, current, key)
    from_new = {j: i for i, j in to_new.items()}
    for j, n in enumerate(new):
        i = from_new.get(j)
        if i is None:
            out.append(n)                                             # the poster just added it
        elif i in to_current:
            out.append(merge_one(before[i], current[to_current[i]], n))
        elif not _same(before[i][key], n[key]):
            out.append(n)                                             # removed by someone else, but the poster rewrote it
    return out + [c for j, c in enumerate(current) if j not in to_current.values()]   # added by other people


def merge_edit(before: Optional[Dict], current: Dict, new: Dict) -> Dict:
    """The entry to save after its original message was edited (see the explanation above)."""
    def merge_sense(b, c, n):
        return {"text": _pick(b and b["text"], c["text"], n["text"]),
                "examples": _merge_list(b and b["examples"], c["examples"], n["examples"], sentences=True)}

    def merge_section(b, c, n):
        return {"pos": _pick(b and b["pos"], c["pos"], n["pos"]),
                "defs": _merge_items(b and b["defs"], c["defs"], n["defs"], "text", merge_sense)}

    def words(entry, label):
        return [w.strip() for w in (entry["related"].get(label) or "").split(",") if w.strip()]

    return {
        "sections": _merge_items(before and before["sections"], current["sections"], new["sections"], "pos", merge_section),
        "etymology": _pick(before and before["etymology"], current["etymology"], new["etymology"]),
        "pronunciation": _pick(before and before["pronunciation"], current["pronunciation"], new["pronunciation"]),
        "related": {label: ", ".join(_merge_list(before and words(before, label), words(current, label), words(new, label)))
                    for label in RELATED_NAMES},
        "other": current["other"],
    }


def message_model(entry: "DictionaryEntry") -> Dict:
    """A parsed message in the same shape as parse_stored_entry, with labels and slashes written the standard way."""
    pron = _one_line(entry.pronunciation or "").strip("/")
    return {
        "term": entry.term,
        "sections": [{"pos": standard_pos(s["pos"]),
                      "defs": [{"text": _one_line(d["text"]), "examples": [_one_line(x) for x in d["examples"] if _one_line(x)]}
                               for d in s["defs"]]} for s in entry.sections],
        "etymology": _one_line(entry.etymology or ""),
        "pronunciation": f"/{pron}/" if pron else "",
        "related": dict(entry.related),
        "other": [],
    }


# ---------------------------------------------------------------------------
# Adding to a word by replying to the message that coined it. Every line of the reply must be one of these,
# so ordinary replies are never mistaken for an addition:
#   Ex: a sentence          (Ex 2: goes under the 2nd meaning; plain Ex: goes under the last one)
#   + another meaning       (v.) - a meaning as another part of speech
#   Etymology: ...          Pronunciation: ...
#   Syn: / Ant: / Derived: / See also:
# ---------------------------------------------------------------------------
def parse_additions(content: str) -> Optional[List[Dict]]:
    """The additions in a reply, or None if any line is something else."""
    out: List[Dict] = []
    for line in (l.strip() for l in content.replace('\r', '').split('\n')):
        if not line:
            continue
        m = re.match(r'^(?:-\s*)?(?:examples?|ex)\s*(\d+)?\s*:\s*(\S.*)$', line, re.IGNORECASE)
        if m:
            out.append({"kind": "example", "text": m.group(2), "number": int(m.group(1)) if m.group(1) else None}); continue
        m = re.match(r'^\+\s+(.*[^\W\d_]{2}.*)$', line)
        if m:
            out.append({"kind": "meaning", "text": m.group(1)}); continue
        m = re.match(r'^\(([^()]{1,20})\)\s*-\s*(\S.*)$', line)
        if m:
            out.append({"kind": "pos", "pos": standard_pos(m.group(1)), "text": m.group(2)}); continue
        m = re.match(ETY_LINE, line, re.IGNORECASE)
        if m and m.group(1).strip():
            out.append({"kind": "Etymology", "text": m.group(1)}); continue
        m = re.match(r'^(?:pronunciation|pron|pr):\s*(\S.*)$', line, re.IGNORECASE)
        if m:
            out.append({"kind": "Pronunciation", "text": "/" + m.group(1).strip().strip('/') + "/"}); continue
        rel = read_related_line(line) if ':' in line else None
        if rel and rel[1]:
            out.append({"kind": rel[0], "text": rel[1]}); continue
        return None
    return out or None


# ---------------------------------------------------------------------------
# Editing or deleting a reply that added to a word. The bot remembers what each reply added as a list of items,
# {"kind", "text", and maybe "number" or "pos"}. "skipped" marks a line that was already in the entry, so it isn't
# the reply's to change or take out.
# ---------------------------------------------------------------------------
def addition_items(additions: List[Dict]) -> List[Dict]:
    """The additions of a reply as items: one per line, and one per word for Synonyms, Antonyms and so on."""
    items = []
    for a in additions:
        texts = a["text"].split(',') if a["kind"] in RELATED_NAMES else [a["text"]]
        items += [{**{k: v for k, v in a.items() if v is not None}, "text": _one_line(t)} for t in texts if _one_line(t)]
    return items


def compare_additions(old: List[Dict], new: List[Dict]):
    """What changed between two versions of a reply: (unchanged items, [(old, new)] rewordings, removed items, added items)."""
    def key(a):
        return a["kind"], a["text"], a.get("number"), a.get("pos")
    old_keys, new_keys = [key(a) for a in old], [key(a) for a in new]
    unchanged = [a for a in old if key(a) in new_keys]
    removed = [a for a in old if key(a) not in new_keys and not a.get("skipped")]
    added = [a for a in new if key(a) not in old_keys]
    reworded = []
    for a in list(removed):
        b = next((b for b in added if (b["kind"], b.get("number"), b.get("pos")) == (a["kind"], a.get("number"), a.get("pos"))), None)
        if b:
            reworded.append((a, b))
            removed.remove(a)
            added.remove(b)
    return unchanged, reworded, removed, added


def change_addition(entry: Dict, old: Dict, new: Optional[Dict] = None) -> bool:
    """Rewords one item in an entry (see parse_stored_entry), or takes it out if there is no new version.
    False if it isn't there anymore, or if taking it out would also take out something else."""
    kind, text = old["kind"], old["text"]
    replacement = [new["text"]] if new else []
    if kind in ("Etymology", "Pronunciation"):
        if not _same(entry[kind.lower()], text):
            return False
        entry[kind.lower()] = "".join(replacement)
        return True
    if kind in RELATED_NAMES:
        words = [w.strip() for w in (entry["related"].get(kind) or "").split(",") if w.strip()]
        i = next((i for i, w in enumerate(words) if _same(w, text)), None)
        if i is None:
            return False
        words[i:i + 1] = replacement
        entry["related"][kind] = ", ".join(words)
        return True
    sections = entry["sections"]
    for s in reversed(range(len(sections))):
        defs = sections[s]["defs"]
        for d in reversed(range(len(defs))):
            sense = defs[d]
            if kind == "example":
                i = next((i for i, x in enumerate(sense["examples"]) if _same(x, text)), None)
                if i is not None:
                    sense["examples"][i:i + 1] = replacement
                    return True
            elif _same(sense["text"], text):
                if new:
                    sense["text"] = new["text"]
                    return True
                if sense["examples"] or (len(sections) == 1 and len(defs) == 1):
                    return False   # someone else's example is under this meaning, or it's the only meaning left
                del defs[d]
                if not defs:
                    del sections[s]
                return True
    return False


# Keep the old function names for compatibility
def parse_dictionary_entries(content: str) -> List[DictionaryEntry]:
    return parse_dictionary_entries_conservative(content)
