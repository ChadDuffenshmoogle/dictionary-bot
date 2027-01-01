# src/dictionary_manager.py
# Reads, adds, and removes dictionary entries and Zoogliography lines in the GitHub repo via GitHubAPI, handling versioning and sorting.
# Related files (what this file needs for certain things):
# - src/github_api.py: all reading and writing of files on GitHub (get_file_content, create_or_update_file).
# - src/dictionary_parser.py: DictionaryEntry, parse_dictionary_entries, sort_key_ignore_punct, and format_entry (reading, sorting, and writing entries).
# - src/config.py: settings and the logger.
# - src/main.py: calls add_entry, add_to_zoogliography (zoog:), remove_from_zoogliography (dezoog:), and dezoog_coined_word (after a word is coined).
# - src/discord_commands.py: calls get_zoogs (!random zoog), find_latest_version, get_all_entries, and autozoog_taken_words / save_autozoog (!autozoog).
# - dictionary-versions/scripts/generate_stats.py: writes the Predicted Unicyclist, Custom Unicyclist, English and Custom English Word sections, Metazoogs, and the Rejected Predictions sections of Zoogliography.txt.

import re
import json
import pytz
from datetime import datetime
from typing import Dict, Optional, List, Tuple
from .github_api import GitHubAPI
from .dictionary_parser import DictionaryEntry, parse_dictionary_entries, sort_key_ignore_punct, format_entry, _clean_term, RELATED_NAMES, parse_stored_entry, merge_edit, change_addition
from .config import BASE_VERSION, FILE_PREFIX, FILE_EXTENSION, logger, ENTRY_PATTERN

# Remembers which Discord message added which word (message id -> word), so editing the message can update the word.
ENTRY_MESSAGES_FILE = "Entry_Messages.json"

# Remembers what each reply added to a word, so editing or deleting the reply can change or undo it.
# {"since": when the bot started keeping track, "replies": {reply id: {"term", "chosen", "items"}}}
REPLY_ADDITIONS_FILE = "Reply_Additions.json"

class DictionaryManager:
    """Manages dictionary operations with GitHub integration."""

    def __init__(self, github_api: GitHubAPI):
        self.github = github_api
        self._cache = {}  # Cache file contents to avoid repeated API calls
        self._replies = None  # Reply_Additions.json, read once and then kept in memory
        self.zoog_error = ""  # Plain-English reason the last zoog:/dezoog: failed, shown in Discord

    def find_latest_version(self) -> str:
        """Reads the version (like v4521) from the first line of the dictionary file."""
        try:
            content = self.github.get_file_content(self.get_filename(""))
            first_line = (content or "").split("\n", 1)[0]
            m = re.search(r"\s(v[\d.]+)\s", first_line, re.IGNORECASE)
            return m.group(1) if m else BASE_VERSION
        except Exception as e:
            logger.error(f"Error finding latest version: {e}")
            return BASE_VERSION

    def get_filename(self, version: str) -> str:
        """Constructs the filename for a given dictionary version."""
        return f"{FILE_PREFIX}{FILE_EXTENSION}"

    def get_dictionary_content(self, version: str) -> Optional[str]:
        """Gets the live dictionary content from GitHub (never cached)."""
        filename = self.get_filename(version)
        logger.info(f"Attempting to get content for: {filename}")

        # Always read the live file: the wiki editor can change it at any time,
        # so a remembered copy would be out of date.
        content = self.github.get_file_content(filename)
        if content:
            logger.info(f"Successfully retrieved content for {filename}")
        else:
            logger.warning(f"Failed to retrieve content for {filename}")

        return content

    def get_all_entries(self, version: str) -> List[DictionaryEntry]:
        """Gets and parses all dictionary entries for a given version."""
        content = self.get_dictionary_content(version)
        if content:
            return parse_dictionary_entries(content)
        return []

    def add_entry(self, term: str, pos: str, definition: str, ety_lines: Optional[List[str]] = None, 
                  example_lines: Optional[List[str]] = None, pronunciation: Optional[str] = None, 
                  additional_info: Optional[List[str]] = None, sections: Optional[List[dict]] = None,
                  etymology: Optional[str] = None, related: Optional[dict] = None) -> bool:
        """Adds a new entry by preserving all original formatting and adding entry in alphabetical order."""
        cdt = pytz.timezone('America/Chicago')
        now = datetime.now(cdt)
        timestamp = now.strftime("%B %d, %Y %I:%M %p CT")
        logger.info(f"Adding new term: '{term}' at {timestamp}")

        # Find latest version
        latest = self.find_latest_version()
        latest_content = self.get_dictionary_content(latest)

        if not latest_content:
            logger.error(f"Could not get content for version {latest}. Cannot add entry.")
            return False

        # No CORPUS section in the file anymore -- check duplicates
        # against the actual parsed dictionary entries instead.
        existing_entries = parse_dictionary_entries(latest_content)   # same copy that gets saved (no second read)
        logger.info(f"Loaded {len(existing_entries)} entries for version {latest}")

        if any(term.lower() == e.term.lower() for e in existing_entries):
            logger.warning(f"Term '{term}' already exists—skipping addition.")
            return False

        new_version = f"v{len(existing_entries) + 1}"

        # Create new entry with appropriate formatting
        if sections is None:
            sections = [{"pos": pos, "defs": [{"text": definition, "example": (example_lines or [""])[0]}]}]
        if etymology is None and ety_lines:
            etymology = " ".join(l.strip() for l in ety_lines if l.strip())
        new_entry_text = self._format_new_entry(term, sections, etymology, pronunciation, related)

        # Split content at the dictionary proper boundary
        if "-----DICTIONARY PROPER-----" in latest_content:
            header_part, body_part = latest_content.split("-----DICTIONARY PROPER-----", 1)
            
            # Update header with new version and timestamp
            new_header = self._update_header(header_part, new_version, timestamp)
            
            # Find insertion point and insert new entry in body
            new_body = self._insert_entry_in_body(body_part, term, new_entry_text)
            new_body = self._sort_body(new_body)   # keep the whole file in order, not just the new word
            
            # Reconstruct the file
            new_content = new_header + "-----DICTIONARY PROPER-----" + new_body
        else:
            logger.error("Could not find dictionary proper section")
            return False

        # Upload to GitHub
        filename = self.get_filename(new_version)
        commit_message = f"Add dictionary {new_version} with new term '{term}'"

        success = self.github.create_or_update_file(filename, new_content, commit_message)

        if success:
            # Clear cache to force refresh for new version
            self._cache.clear()
            logger.info(f"Successfully created {filename}")
            return True
        else:
            logger.error(f"Failed to upload {filename}")
            return False

    def _zoog_timestamp(self) -> str:
        cdt = pytz.timezone('America/Chicago')
        now = datetime.now(cdt)
        return now.strftime("%B %d, %Y %I:%M %p CT")

    def _strip_zoog_header(self, content: str) -> str:
        """Removes the existing 'ZOOGLIOGRAPHY - <timestamp>' header line
        (and the blank line after it) if present, leaving just the body."""
        return re.sub(r'^ZOOGLIOGRAPHY - .+\n\n?', '', content, count=1)

    def add_to_zoogliography(self, text: str) -> bool:
        """Adds a line to the single Zoogliography.txt file in the repo,
        keeping the whole list alphabetized the same way the dictionary
        itself is (sort_key_ignore_punct). Creates the file if it doesn't
        exist. Unlike the dictionary, this file has no versioning -- it's
        just overwritten in place each time. Keeps a dictionary-style
        header (title + last-updated timestamp) at the top, refreshed on
        every change."""
        self.zoog_error = ""
        existing = self.github.get_file_content("Zoogliography.txt")
        if existing is None and self.github.last_status != 404:
            # Reading failed: stop here so the whole list isn't overwritten by this one word
            self.zoog_error = self.github.last_error
            return False
        existing = existing or ""
        body = self._strip_zoog_header(existing).strip("\n")

        # Keep the Predicted sections (autozoogs) separate: sort only
        # the lines above the first one, then put them all back.
        marker = "--- Predicted "
        body, found, predicted = body.partition(marker)
        body = body.strip("\n")

        lines = [line for line in body.split("\n") if line.strip()] if body else []
        lines.append(text)
        lines = sorted(set(lines), key=sort_key_ignore_punct)

        new_body = "\n".join(lines)
        if found:
            new_body += f"\n\n{marker}{predicted}"
        new_content = f"ZOOGLIOGRAPHY - {self._zoog_timestamp()}\n\n{new_body}"
        commit_message = f"Add to Zoogliography: '{text[:60]}'"

        success = self.github.create_or_update_file("Zoogliography.txt", new_content, commit_message)
        if success:
            logger.info(f"Added to Zoogliography: {text}")
        else:
            self.zoog_error = self.github.last_error
            logger.error(f"Failed to add to Zoogliography: {text}")
        return success
        
    def _remove_zoog_lines(self, existing: str, targets: set):
        """Goes through every section of Zoogliography.txt (the main list, the Predicted sections and Rejected Predictions) and removes anything that exactly matches
        one of `targets` (already lowercase). Returns (new file text, whether anything was removed)."""
        body = self._strip_zoog_header(existing)
        lines = body.split("\n")
        new_lines = []
        changed = False
        in_rejected = False
        for line in lines:
            if line.strip().startswith("--- Rejected Predictions"):
                in_rejected = True
                new_lines.append(line)
                continue
            if line.strip().startswith("---"):
                in_rejected = False
                new_lines.append(line)   # section headings (and the Seed line) are never removed
                continue
            if in_rejected and line.strip():
                if " | " in line:
                    # Rejected autozoog saved as "word | match": remove the whole line if the word matches
                    if line.split(" | ")[0].strip().lower() in targets:
                        changed = True
                        continue
                else:
                    # Older rejected autozoogs share one comma-separated line: remove only the matching piece
                    parts = [p.strip() for p in line.split(",") if p.strip()]
                    kept = [p for p in parts if p.lower() not in targets]
                    if len(kept) < len(parts):
                        changed = True
                        if kept:
                            new_lines.append(", ".join(kept))
                        continue
            if line.strip().lower() in targets:
                # Whole line matches: remove the entire line
                changed = True
                continue
            if "/" in line:
                # Slash-joined zoog: remove only the matching piece
                parts = [p.strip() for p in line.split("/")]
                kept = [p for p in parts if p.lower() not in targets]
                if len(kept) < len(parts):
                    changed = True
                    if kept:
                        new_lines.append(" / ".join(kept))
                    continue
            new_lines.append(line)

        new_body = "\n".join(new_lines).strip("\n")
        return f"ZOOGLIOGRAPHY - {self._zoog_timestamp()}\n\n{new_body}", changed

    def remove_from_zoogliography(self, text: str) -> bool:
        """Removes a line matching `text` from Zoogliography.txt (exact
        match, case-insensitive, ignoring surrounding whitespace). Returns
        False if the file doesn't exist or no line matches."""
        self.zoog_error = ""
        existing = self.github.get_file_content("Zoogliography.txt")
        if not existing:
            self.zoog_error = self.github.last_error or "`Zoogliography.txt` is empty."
            return False

        new_content, changed = self._remove_zoog_lines(existing, {text.strip().lower()})
        if not changed:
            self.zoog_error = f"'{text}' isn't in the Zoogliography. It has to match a whole line, or one piece of a ` / ` line (capital letters don't matter)."
            logger.warning(f"'{text}' not found in Zoogliography, nothing removed")
            return False

        commit_message = f"Remove from Zoogliography: '{text[:60]}'"
        success = self.github.create_or_update_file("Zoogliography.txt", new_content, commit_message)
        if success:
            logger.info(f"Removed from Zoogliography: {text}")
        else:
            self.zoog_error = self.github.last_error
            logger.error(f"Failed to remove from Zoogliography: {text}")
        return success

    def dezoog_coined_word(self, term: str):
        """Called after a word is coined. Removes the word, and each of its " / " spellings, from
        every section of the Zoogliography (exact matches only, capital letters don't matter).
        Returns True if something was removed, False if it wasn't a zoog, or None if the save failed
        (the reason is in self.zoog_error)."""
        self.zoog_error = ""
        targets = {term.strip().lower()} | {p.strip().lower() for p in re.split(r"\s+/\s+", term) if p.strip()}
        existing = self.github.get_file_content("Zoogliography.txt")
        if not existing:
            if self.github.last_status == 404:
                return False
            self.zoog_error = self.github.last_error or "couldn't read `Zoogliography.txt`."
            return None
        new_content, changed = self._remove_zoog_lines(existing, targets)
        if not changed:
            return False
        if self.github.create_or_update_file("Zoogliography.txt", new_content, f"De-zoog coined word: '{term[:60]}'"):
            logger.info(f"De-zooged coined word: {term}")
            self.add_to_former_zoogs(term)
            return True
        self.zoog_error = self.github.last_error
        logger.error(f"Failed to de-zoog coined word: {term}")
        return None

    def add_to_former_zoogs(self, term: str) -> bool:
        """Adds a just-de-zooged word to the "Former Zoogs" category on the website (site/categories.json).
        A failure here is only logged: the word is already coined and de-zooged either way.
        Sets self.former_zoog_count to the category's new size when the word was newly added (else None),
        so main.py can celebrate every 25th former zoog."""
        self.former_zoog_count = None
        cats = self.github.get_json_file("site/categories.json", {}) or {}
        cat_list = cats.get("categories")
        if not isinstance(cat_list, list):
            logger.warning("Couldn't read site/categories.json, so the word wasn't added to Former Zoogs")
            return False
        cat = next((c for c in cat_list if c.get("name") == "Former Zoogs"), None)
        if cat is None:
            cat = {"name": "Former Zoogs", "words": []}
            cat_list.append(cat)
            cat_list.sort(key=lambda c: c["name"].lower())
        if any(w.lower() == term.lower() for w in cat["words"]):
            return True
        cat["words"].append(term)
        ok = self.github.create_or_update_file(
            "site/categories.json", json.dumps(cats, indent=2, ensure_ascii=False) + "\n",
            f"Edit categories: add '{term[:60]}' to Former Zoogs")
        if ok:
            self.former_zoog_count = len(cat["words"])
        else:
            logger.warning(f"Couldn't add '{term}' to Former Zoogs")
        return ok

    # What !autozoog zoog calls each section of Zoogliography.txt -> how that section's heading starts
    ZOOG_CATEGORIES = {
        "authentic": "",   # the main list, above the first heading
        "unicyclist": "--- Predicted Unicyclist",
        "custom-unicyclist": "--- Predicted Custom Unicyclist",
        "english": "--- Predicted English",
        "custom-english": "--- Predicted Custom English",
        "rejected": "--- Rejected",
        "meta": "--- Metazoogs",
    }

    def autozoog_taken_words(self) -> Optional[Tuple[List[str], List[str], Dict[str, List[str]]]]:
        """(every spelling in the dictionary, those plus every zoog, {category: its zoogs}).
        A new autozoog stays clear of the second list. Returns None if either file couldn't be read."""
        self.zoog_error = ""
        zoogs = self.github.get_file_content("Zoogliography.txt")
        entries = self.get_all_entries(self.find_latest_version()) if zoogs else []
        if not zoogs or not entries:
            self.zoog_error = self.github.last_error or "couldn't read the dictionary or the Zoogliography."
            return None
        def split(terms):
            return [part.strip() for t in terms for part in re.split(r"\s+/\s+", t) if part.strip()]
        spellings = split(e.term for e in entries)
        lines = {name: [] for name in self.ZOOG_CATEGORIES}
        current = "authentic"
        for line in self._strip_zoog_header(zoogs).split("\n"):
            if line.startswith("---"):
                current = next((n for n, start in self.ZOOG_CATEGORIES.items() if start and line.startswith(start)), current)
            else:
                # rejected lines look like "word | what it was too close to"; authentic ones can end in a "(n.)" tag
                lines[current].append(re.sub(r"\s*\([^)]*\.\)\s*$", "", line.split(" | ")[0]))
        by_category = {name: split(found) for name, found in lines.items()}
        return spellings, spellings + [z for found in by_category.values() for z in found], by_category

    def save_autozoog(self, word: str, kind: str = "unicyclist", custom: bool = False) -> bool:
        """Adds a word to its kind's section of Zoogliography.txt (Unicyclist or English), kept A to Z,
        or to that kind's "Predicted Custom" section if it was made with custom letters or overlap.
        Every word made from other zoogs goes in the one "Metazoogs" section.
        The commit says [skip ci] so the website isn't rebuilt (its Zoogliography reads the file directly)."""
        self.zoog_error = ""
        existing = self.github.get_file_content("Zoogliography.txt")
        if not existing:
            self.zoog_error = self.github.last_error or "`Zoogliography.txt` is empty."
            return False
        marker = f"--- Predicted {'Custom ' if custom else ''}{kind.capitalize()} Word ---" if kind != "zoog" else "--- Metazoogs ---"
        above, found, rest = self._strip_zoog_header(existing).partition(marker)
        if not found:
            self.zoog_error = f"`Zoogliography.txt` has no `{marker}` section."
            return False
        next_section = rest.find("\n---")   # the next section (or the Seed line) comes right after
        below = rest[next_section:] if next_section != -1 else ""
        section = rest[:next_section] if next_section != -1 else rest
        words = sorted({l.strip() for l in section.split("\n") if l.strip()} | {word}, key=str.lower)
        new_content = (f"ZOOGLIOGRAPHY - {self._zoog_timestamp()}\n\n{above.lstrip()}{marker}\n"
                       + "\n".join(words) + "\n" + below)
        if self.github.create_or_update_file("Zoogliography.txt", new_content, f"Add {'metazoog' if kind == 'zoog' else ('custom ' if custom else '') + kind + ' autozoog'}: '{word}' [skip ci]"):
            logger.info(f"Added {kind} autozoog: {word}")
            return True
        self.zoog_error = self.github.last_error
        logger.error(f"Failed to add {kind} autozoog: {word}")
        return False

    def get_zoogs(self) -> List[str]:
        """Returns the Zoogliography lines, excluding the header and the
        Predicted sections."""
        existing = self.github.get_file_content("Zoogliography.txt")
        if not existing:
            return []
        body = self._strip_zoog_header(existing).split("--- Predicted ", 1)[0]
        return [line.strip() for line in body.split("\n") if line.strip()]

    def replace_entry(self, old_term: str, term: str, pos: str, definition: str,
                      pronunciation: Optional[str] = None, sections: Optional[List[dict]] = None,
                      etymology: Optional[str] = None, related: Optional[dict] = None,
                      new: Optional[dict] = None, before: Optional[dict] = None) -> bool:
        """Swaps the entry called old_term for an edited version (the word itself may change).
        Saved as a new dictionary version, like adding a word.
        With `new` (the edited message, see message_model), anything other people added to the entry is kept.
        `before` is the message as it was before the edit, if the bot still remembers it."""
        latest = self.find_latest_version()
        latest_content = self.get_dictionary_content(latest)
        if not latest_content or "-----DICTIONARY PROPER-----" not in latest_content:
            logger.error(f"Could not read the dictionary ({latest}). Cannot edit entry.")
            return False

        header_part, body_part = latest_content.split("-----DICTIONARY PROPER-----", 1)
        lines = body_part.split('\n')
        same = lambda a, b: ' '.join(a.split()).lower() == ' '.join(b.split()).lower()   # extra spaces don't matter
        old_unit = next((u for u in self._parse_units(lines) if same(u[3], old_term)), None)
        if not old_unit:
            logger.warning(f"Entry '{old_term}' not found in {latest}, nothing edited.")
            return False

        # A new spelling may not be the same as a different entry that already exists
        if term.strip().lower() != old_term.strip().lower():
            if any(term.lower() == e.term.lower() for e in parse_dictionary_entries(latest_content)):
                logger.warning(f"Term '{term}' already exists, cannot rename '{old_term}' to it.")
                return False

        # Take the old entry out (and one leftover blank line), then put the new one in its alphabetical place
        start, end = old_unit[1], old_unit[2]
        other = None
        if new:
            current = parse_stored_entry(lines[start:end + 1])
            if not current:
                self.github.last_error = "This entry has an unusual layout, so it has to be edited on the wiki. Nothing was changed."
                return False
            merged = merge_edit(before, current, new)
            sections, etymology, pronunciation = merged["sections"], merged["etymology"], merged["pronunciation"]
            related, other = merged["related"], merged["other"]
        del lines[start:end + 1]
        if 0 < start < len(lines) and not lines[start].strip() and not lines[start - 1].strip():
            del lines[start]

        if sections is None:
            sections = [{"pos": pos, "defs": [{"text": definition, "example": ""}]}]
        new_entry_text = format_entry(term, sections, etymology, pronunciation, related, other)
        new_body = self._sort_body(self._insert_entry_in_body('\n'.join(lines), term, new_entry_text))
        if new_body == body_part:
            logger.info(f"Entry '{old_term}' is already up to date, nothing to save.")
            return True

        new_version = f"v{len(parse_dictionary_entries(latest_content))}"
        timestamp = datetime.now(pytz.timezone('America/Chicago')).strftime("%B %d, %Y %I:%M %p CT")
        new_content = self._update_header(header_part, new_version, timestamp) + "-----DICTIONARY PROPER-----" + new_body

        # This wording is on purpose: the stats script only counts commits that say "with new term" as new words,
        # and reads "renamed 'old' to 'new'" to keep a renamed word's original add date.
        if term != old_term:
            commit_message = f"Edit dictionary {new_version}: renamed '{old_term}' to '{term}'"
        else:
            commit_message = f"Edit dictionary {new_version}: updated entry '{term}'"

        success = self.github.create_or_update_file(self.get_filename(new_version), new_content, commit_message)
        if success:
            self._cache.clear()
            logger.info(f"Successfully edited entry '{old_term}' -> '{term}' in {new_version}")
        else:
            logger.error(f"Failed to upload {new_version} while editing '{old_term}'")
        return success

    def get_entry_message_term(self, message_id) -> Optional[str]:
        """The word that the given Discord message added (None if this message isn't linked to one)."""
        links = self.github.get_json_file(ENTRY_MESSAGES_FILE, {}) or {}
        return links.get(str(message_id))

    def save_entry_message(self, message_id, term: str) -> bool:
        """Remembers which word a Discord message added, so editing that message can update the word later."""
        links = self.github.get_json_file(ENTRY_MESSAGES_FILE, {}) or {}
        links[str(message_id)] = term
        success = self.github.create_or_update_file(
            ENTRY_MESSAGES_FILE,
            json.dumps(links, indent=2, ensure_ascii=False),
            f"Link Discord message {message_id} to entry '{term[:60]}' [skip ci]"
        )
        if not success:
            logger.warning(f"Could not save the message link for '{term}'")
        return success

    def _format_new_entry(self, term: str, sections: List[dict], etymology: Optional[str] = None,
                          pronunciation: Optional[str] = None, related: Optional[dict] = None) -> str:
        """One line for a plain entry, a hyphen block for anything richer."""
        return format_entry(term, sections, etymology, pronunciation, related)

    def terms_for_message(self, message_id) -> List[str]:
        """The word or words that a Discord message coined (empty if the message isn't linked to any)."""
        mid = str(message_id)
        names = []
        added = (self.github.get_json_file(ENTRY_MESSAGES_FILE, {}) or {}).get(mid)
        if added:
            names.append(added)
        links = (self.github.get_json_file("Message_Links.json", {}) or {}).get("words") or {}
        names += [w for w, saved in links.items() if str(saved).split("/")[-1] == mid]
        dates = (self.github.get_json_file("Word_Dates.json", {}) or {}).get("words") or {}
        names += [w for w, info in dates.items() if str(info.get("message_id", "")).split("/")[-1] == mid]
        return self.current_names(names)

    def current_names(self, names: List[str]) -> List[str]:
        """What these words are called in the dictionary now (words that are gone are left out)."""
        if not names:
            return []

        content = self.get_dictionary_content(self.find_latest_version()) or ""
        current = {e.term.lower(): e.term for e in parse_dictionary_entries(content)}
        renames = None
        found = []
        for name in names:
            key = name.strip().lower()
            if key not in current:   # the word was renamed since: follow its renames, oldest first
                if renames is None:
                    renames = [re.search(r"renamed? '(.+)' to '(.+)'", c["commit"]["message"])
                               for c in reversed(self.github.list_commits())]
                for m in renames:
                    if m and m.group(1).strip().lower() == key:
                        key = m.group(2).strip().lower()
            if key in current and current[key] not in found:
                found.append(current[key])
        return found

    def reply_additions(self) -> dict:
        """What every reply added to a word (see REPLY_ADDITIONS_FILE). Raises an error if it can't be read, so a
        failed read never looks like an empty list."""
        if self._replies is None:
            content = self.github.get_file_content(REPLY_ADDITIONS_FILE)
            if content is not None:
                self._replies = json.loads(content)
            elif self.github.last_status == 404:   # nothing saved yet: start keeping track now
                self._replies = {"since": datetime.now(pytz.utc).isoformat(), "replies": {}}
            else:
                raise RuntimeError(self.github.last_error or f"{REPLY_ADDITIONS_FILE} couldn't be read.")
        return self._replies

    def save_reply_additions(self, message_id, record: Optional[dict]) -> bool:
        """Remembers what a reply added (record = None forgets the reply)."""
        saved = self.reply_additions()
        if record:
            saved["replies"][str(message_id)] = record
        else:
            saved["replies"].pop(str(message_id), None)
        success = self.github.create_or_update_file(
            REPLY_ADDITIONS_FILE,
            json.dumps(saved, indent=2, ensure_ascii=False),
            f"Update what reply {message_id} added [skip ci]"
        )
        if not success:
            logger.warning(f"Could not save what reply {message_id} added")
        return success

    def add_to_entry(self, term: str, additions: List[dict], reworded=(), removed=()) -> str:
        """Adds lines to an existing entry (from a reply, see addition_items). Adding never replaces or removes anything.
        reworded = [(old item, new item)] and removed = [item] are for a reply that was edited or deleted; they only touch
        what that reply added. Returns "" if it was saved, or the reason why not.
        Marks added lines that were already there as "skipped", and removed ones that had to stay as "left"."""
        for a in list(additions) + list(removed):
            a.pop("skipped", None)
            a.pop("left", None)
        latest_content = self.get_dictionary_content(self.find_latest_version())
        if not latest_content or "-----DICTIONARY PROPER-----" not in latest_content:
            return self.github.last_error or "The dictionary couldn't be read."
        header_part, body_part = latest_content.split("-----DICTIONARY PROPER-----", 1)
        lines = body_part.split('\n')
        unit = next((u for u in self._parse_units(lines) if u[3].lower() == term.lower()), None)
        if not unit:
            return f"'{term}' isn't in the dictionary."
        start, end = unit[1], unit[2]
        inner = [l.strip() for l in lines[start:end + 1] if l.strip() and not re.match(r'^-{20,}$', l.strip())]
        original = inner
        if reworded or removed:
            entry = parse_stored_entry(inner)
            if not entry:
                return "This entry has an unusual layout, so it has to be edited on the wiki."
            for old, new in reworded:
                if not change_addition(entry, old, new):
                    return f"\"{old['text'][:80]}\" was changed or removed since, so it has to be edited on the wiki."
            for a in sorted(removed, key=lambda a: a["kind"] != "example"):   # examples first, then the meanings above them
                if not change_addition(entry, a):
                    a["left"] = True
            text = format_entry(entry["term"], entry["sections"], entry["etymology"], entry["pronunciation"], entry["related"], entry["other"])
            inner = [l for l in text.split('\n') if not re.match(r'^-{20,}$', l)]

        # Split the entry into its meanings (with their examples) and the labeled lines after them.
        label_re = re.compile(r'^(?:-\s*)?(etymology|pronunciation|synonyms?|antonyms?|derived terms?|see also|notes)\s*:\s*(.*)$', re.IGNORECASE)
        standard = {"et": "Etymology", "pr": "Pronunciation", "sy": "Synonyms", "an": "Antonyms", "de": "Derived Terms", "se": "See Also"}
        meanings, labeled, other = [], {}, []
        for line in inner:
            m = label_re.match(line)
            label = standard.get(m.group(1)[:2].lower()) if m else None
            if label and label not in labeled:
                labeled[label] = m.group(2).strip()
            elif m or labeled or other:
                other.append(line)          # notes and anything unusual is kept exactly as it is
            else:
                meanings.append(line)

        def is_section(line):               # "word (n.) - ..."
            return not line.startswith('- ') and not re.match(r'^\d+\.\s', line) and bool(re.match(ENTRY_PATTERN, line))

        def is_meaning(line):
            return is_section(line) or bool(re.match(r'^\d+\.\s', line))

        if not meanings or not is_section(meanings[0]):
            return "This entry has an unusual layout, so it has to be edited on the wiki."

        def add_meaning(section_start, text):
            """Adds a numbered meaning at the end of the part of speech that starts at this line."""
            stop = next((i for i in range(section_start + 1, len(meanings)) if is_section(meanings[i])), len(meanings))
            count = sum(is_meaning(l) for l in meanings[section_start:stop])
            if count == 1:                  # it had one meaning, so that one becomes number 1
                m = re.match(ENTRY_PATTERN, meanings[section_start])
                if not re.match(r'^1\.\s', m.group(3)):
                    meanings[section_start] = f"{m.group(1)} ({m.group(2)}) - 1. {m.group(3)}"
            meanings.insert(stop, f"{count + 1}. {text}")

        for a in additions:
            kind, text = a["kind"], re.sub(r'\s+', ' ', a["text"]).strip()
            sections = [i for i, l in enumerate(meanings) if is_section(l)]
            if kind == "example":
                starts = [i for i, l in enumerate(meanings) if is_meaning(l)]
                n = a.get("number") or len(starts)
                if not 1 <= n <= len(starts):
                    return f"'{term}' has {len(starts)} meaning{'s' if len(starts) != 1 else ''}, so there is no meaning {n}."
                stop = starts[n] if n < len(starts) else len(meanings)
                if f"- Example: {text}" not in meanings:
                    meanings.insert(stop, f"- Example: {text}")
                else:
                    a["skipped"] = True
            elif kind == "meaning":
                add_meaning(sections[-1], text)
            elif kind == "pos":
                same = next((i for i in sections if re.match(ENTRY_PATTERN, meanings[i]).group(2).lower() == a["pos"].lower()), None)
                if same is not None:
                    add_meaning(same, text)
                else:
                    word = re.match(ENTRY_PATTERN, meanings[0]).group(1)
                    meanings.append(f"{word} ({a['pos']}) - {text}")
            elif kind in ("Etymology", "Pronunciation"):
                if labeled.get(kind):
                    article = "an" if kind == "Etymology" else "a"
                    return f"'{term}' already has {article} {kind.lower()}. To change it, edit the word on the wiki."
                labeled[kind] = text
            else:                           # Synonyms, Antonyms, Derived Terms, See Also
                have = labeled.get(kind, "")
                known = {w.strip().lower() for w in have.split(',')}
                new = [w.strip() for w in text.split(',') if w.strip() and w.strip().lower() not in known]
                labeled[kind] = ", ".join(x for x in [have] + new if x)
                if not new:
                    a["skipped"] = True

        result = list(meanings)
        result += [f"{k}: {labeled[k]}" for k in ("Etymology", "Pronunciation") if labeled.get(k)]
        result += other
        result += [f"{k}: {labeled[k]}" for k in RELATED_NAMES if labeled.get(k)]
        if result == original:
            return "" if reworded or removed else "That is already in the entry."
        if len(result) > 1:
            result = ["-" * 45] + result + ["-" * 45]
        lines[start:end + 1] = result

        version = f"v{len(parse_dictionary_entries(latest_content))}"
        timestamp = datetime.now(pytz.timezone('America/Chicago')).strftime("%B %d, %Y %I:%M %p CT")
        new_content = self._update_header(header_part, version, timestamp) + "-----DICTIONARY PROPER-----" + '\n'.join(lines)
        if self.github.create_or_update_file(self.get_filename(version), new_content,
                                             f"Edit dictionary {version}: updated entry '{term}'"):
            self._cache.clear()
            logger.info(f"Added to entry '{term}' from a reply")
            return ""
        return self.github.last_error or "Saving to GitHub failed."

    def _update_header(self, header_part: str, new_version: str, timestamp: str) -> str:
        """Update the header with the new version and timestamp."""
        lines = header_part.split('\n')
        lines[0] = f"{FILE_PREFIX} {new_version} - {timestamp}"
        return '\n'.join(lines)

    def _parse_units(self, lines: List[str]) -> list:
        """Finds each entry in the dictionary body: a list of (sort_key, start_line, end_line, term)."""
        # Parse the body into atomic units (hyphen blocks or simple entries)
        units = []  # List of (sort_key, start_line, end_line, term_name)
        i = 0
        
        while i < len(lines):
            line = lines[i].strip()
            
            # Check if this line starts a hyphen block
            if line.startswith('-----') and len(line) > 10:
                block_start = i
                block_term = None
                
                # Find the main entry line and the end of the block
                j = i + 1
                while j < len(lines):
                    inner_line = lines[j].strip()
                    
                    # Found closing hyphens
                    if inner_line.startswith('-----') and len(inner_line) > 10:
                        # This is the end of the block
                        block_end = j
                        if block_term:
                            units.append((sort_key_ignore_punct(block_term), block_start, block_end, block_term))
                        i = j + 1
                        break
                    
                    # Look for the main entry line
                    if (not block_term and inner_line and 
                        not inner_line.startswith(('Etymology:', 'Ex:', 'Example:', '- ', 'Derived Terms:', 'Synonyms:', 'Antonyms:', 'See Also:', 'Notes:', 'Pronunciation:')) and
                        not re.match(r'^\d+\.\s', inner_line)):
                        term = self._extract_term_from_line(inner_line)
                        if term:
                            block_term = term
                    
                    j += 1
                else:
                    # Reached end of lines without finding closing hyphens
                    i += 1
            
            # Check if it's a simple entry
            elif line and not line.startswith('-----'):
                term = self._extract_term_from_line(line)
                if term:
                    units.append((sort_key_ignore_punct(term), i, i, term))
                i += 1
            else:
                i += 1
        
        return units

    def _insert_entry_in_body(self, body_part: str, new_term: str, new_entry_text: str) -> str:
        """Insert the new entry in alphabetical order in the dictionary body."""
        new_sort_key = sort_key_ignore_punct(new_term)
        logger.info(f"Inserting '{new_term}' with sort key: '{new_sort_key}'")
        
        lines = body_part.split('\n')
        
        units = self._parse_units(lines)
        
        # Find insertion point among the units
        insertion_point = None
        for sort_key, start_line, _end_line, term_name in units:
            if new_sort_key < sort_key:
                insertion_point = start_line
                logger.info(f"Found insertion point before '{term_name}' at line {start_line}")
                break
        
        # Insert the new entry
        if insertion_point is not None:
            # Add spacing before if needed
            if insertion_point > 0 and lines[insertion_point - 1].strip() != "":
                lines.insert(insertion_point, "")
                insertion_point += 1
            
            # Insert the new entry
            entry_lines = new_entry_text.split('\n')
            for j, entry_line in enumerate(entry_lines):
                lines.insert(insertion_point + j, entry_line)
            
            # Add spacing after
            next_line_index = insertion_point + len(entry_lines)
            if next_line_index < len(lines) and lines[next_line_index].strip() != "":
                lines.insert(next_line_index, "")
        else:
            # Add at the end
            if lines and lines[-1].strip() != "":
                lines.append("")
            entry_lines = new_entry_text.split('\n')
            lines.extend(entry_lines)
            lines.append("")
        
        return '\n'.join(lines)

    def _sort_body(self, body_part: str) -> str:
        """Re-sorts every entry in the dictionary body, so entries that ended up out of order
        (old sorting rules, wiki edits) move to the right spot. Each entry keeps its exact text,
        including any loose lines under it (those stay attached to the entry above them).
        Entries with the same sort key keep their current order. One blank line goes between entries."""
        lines = body_part.split('\n')
        units = self._parse_units(lines)
        if not units:
            return body_part
        starts = [u[1] for u in units]
        prefix = lines[:starts[0]]                      # anything before the first entry stays on top
        chunks = []
        for n, (key, start, _end, _term) in enumerate(units):
            stop = starts[n + 1] if n + 1 < len(starts) else len(lines)
            chunk = lines[start:stop]
            while chunk and not chunk[-1].strip():     # trailing blank lines are rebuilt below
                chunk.pop()
            chunks.append((key, '\n'.join(chunk)))
        chunks.sort(key=lambda c: c[0])                # sort() keeps ties in their current order
        return '\n'.join(prefix + ['']) + '\n\n'.join(text for _key, text in chunks) + '\n'

    def _extract_term_from_line(self, line: str) -> Optional[str]:
        """Extract the main term from a line for sorting purposes."""
        line = line.strip()
        
        # Try standard pattern first: term (pos) - definition
        match = re.match(ENTRY_PATTERN, line)
        if match:
            raw_term = match.group(1)
            # Remove pronunciation markers to get clean term
            return _clean_term(raw_term)
        
        # Try flexible pattern for entries that might not match exactly
        if '(' in line and ')' in line and ' - ' in line:
            parts = line.split(' - ', 1)
            if len(parts) == 2:
                left_part = parts[0].strip()
                # Find the last parentheses (this should be the POS)
                paren_matches = list(re.finditer(r'\(([^)]+)\)', left_part))
                if paren_matches:
                    last_paren = paren_matches[-1]
                    term_part = left_part[:last_paren.start()].strip()
                    # Clean pronunciation markers
                    return _clean_term(term_part)
        
        # Try simpler pattern matching
        simple_match = re.match(r'^([^(]+?)\s*\([^)]+\)\s*-', line)
        if simple_match:
            term = simple_match.group(1).strip()
            # Clean pronunciation markers
            return _clean_term(term)
        
        return None
