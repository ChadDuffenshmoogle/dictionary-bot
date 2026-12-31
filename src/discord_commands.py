# src/discord_commands.py
# Discord commands cog: dictionary lookup, stats, charts, random entries/zoogs, streak, and help, backed by DictionaryManager.

import asyncio
import discord
import os
import random
import re
import pytz
from datetime import datetime, timezone
from typing import TYPE_CHECKING
from discord.ext import commands
from .autozoog import KINDS, MEMORY, make_autozoog, autozoog_chain, dictionary_text, show
from .dictionary_parser import count_dictionary_entries, parse_dictionary_entries, parse_message_as_entry
from wordcloud import WordCloud
import matplotlib
matplotlib.use('Agg')  # Set backend before importing pyplot
import matplotlib.pyplot as plt
from io import BytesIO

# To avoid circular imports for type hinting
if TYPE_CHECKING:
    from .dictionary_manager import DictionaryManager

from .config import logger, AUTOZOOG_IDS, EXTRA_ADMIN_IDS, NUDGE_CHANNEL_ID

ROULETTE_REPEAT_HOURS = 3   # how long before !roulette can pick a command that mostly repeats itself again

def is_bot_admin(ctx: commands.Context) -> bool:
    """True for anyone with Manage Server, plus the people listed in config.py."""
    return ctx.permissions.manage_guild or ctx.author.id in EXTRA_ADMIN_IDS

def admin_only(also=()):
    """Put above a command so only bot admins can use it, plus any user ids in `also`. Everyone else gets the usual missing-permission error."""
    async def check(ctx: commands.Context) -> bool:
        if not is_bot_admin(ctx) and ctx.author.id not in also:
            raise commands.MissingPermissions(["manage_guild"])
        return True
    return commands.check(check)

class DictionaryCommands(commands.Cog):
    def __init__(self, bot: commands.Bot, dict_manager: "DictionaryManager"):
        self.bot = bot
        self.dict_manager = dict_manager
        self.roulette_last_used = {}   # when !roulette last picked each command that mostly repeats itself (forgotten on restart)
        logger.info("DictionaryCommands cog initialized.")

    def _read_saved_json(self, path: str) -> dict:
        """Reads a saved file that is about to be added to. Stops the command if it can't be read, because
        saving after a failed read would replace everything already in it."""
        import json
        github = self.dict_manager.github
        content = github.get_file_content(path)
        if content is None:
            if github.last_status == 404:   # the file doesn't exist yet
                return {}
            raise RuntimeError(f"couldn't read {path}, so nothing was saved. {github.last_error}")
        return json.loads(content)

    @commands.command(name='scanhistory')
    @admin_only()
    async def scan_history(self, ctx: commands.Context):
        """Admins only. Reads this channel's messages from before Sep 1, 2025 to find when old words were coined.

        Saves two files to the dictionary repo:
          - Word_Dates.json: words whose original entry message was found ("word (pos) - definition"),
            with the exact date and time and the message id. The stats and Wrapped use these.
          - Word_Dates_Review.json: words with no entry message, with the first few messages that mention
            them (date, link, and a short snippet) so a person can pick the right date by hand.
        Message authors are not saved. Running it again only adds dates for words that have none yet: the dates
        already in Word_Dates.json are never changed. The review file is rebuilt."""
        import json
        content = self.dict_manager.get_dictionary_content(self.dict_manager.find_latest_version())
        if not content:
            await ctx.send("❌ Couldn't read the dictionary, so the scan didn't start.")
            return
        # every spelling ("a / b" counts as a and b) points back to the word as written in the dictionary
        spelling_to_term = {}
        for e in parse_dictionary_entries(content):
            spelling_to_term.setdefault(e.term.strip().lower(), e.term)
            for part in re.split(r"\s+/\s+", e.term):
                if part.strip():
                    spelling_to_term.setdefault(part.strip().lower(), e.term)
        # one big pattern that finds any word in ordinary text (longest spellings first, whole words only)
        spellings = sorted((k for k in spelling_to_term if len(k) >= 3), key=len, reverse=True)
        mention_re = re.compile(r"(?<![\w])(?:" + "|".join(map(re.escape, spellings)) + r")(?![\w])", re.IGNORECASE)

        exact, mentions = {}, {}
        status = await ctx.send("🔎 Scanning the channel history before Sep 2025… 0 messages so far.")
        count = 0
        # Words added after Aug 13, 2025 already have exact dates from the commit history, so only
        # messages before Sep 1, 2025 are read (a couple of weeks of overlap, to be safe).
        cutoff = datetime(2025, 9, 1, tzinfo=timezone.utc)
        async for msg in ctx.channel.history(limit=None, oldest_first=True, before=cutoff):
            count += 1
            if count % 2000 == 0:
                await status.edit(content=f"🔎 Scanning the channel history… {count:,} messages so far.")
            if msg.author.bot or not msg.content:
                continue
            when = msg.created_at.isoformat().replace("+00:00", "Z")
            parsed = parse_message_as_entry(msg.content)
            if parsed:
                term = spelling_to_term.get(parsed.term.strip().lower())
                if term and term not in exact:
                    exact[term] = {"timestamp": when, "message_id": str(msg.id)}
                    continue
            for m in mention_re.finditer(msg.content):
                term = spelling_to_term.get(m.group(0).lower())
                if term and term not in exact and len(mentions.setdefault(term, [])) < 3 \
                        and all(c["message_id"] != str(msg.id) for c in mentions[term]):
                    start = max(0, m.start() - 60)
                    mentions[term].append({"timestamp": when, "message_id": str(msg.id),
                                           "snippet": msg.content[start:m.end() + 60].replace("\n", " ")})

        # Every date already saved (found or picked by hand) wins over this scan, so re-running it never loses any.
        exact.update(self._read_saved_json("Word_Dates.json").get("words") or {})
        all_terms = sorted(set(spelling_to_term.values()), key=str.lower)
        review = {t: mentions[t] for t in all_terms if t not in exact and t in mentions}
        missing = [t for t in all_terms if t not in exact and t not in mentions]
        dates_file = {"note": 'Entries with "source": "review" were picked by hand from Word_Dates_Review.json and are kept when the scan runs again.',
                      "scanned": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
                      "channel_id": str(ctx.channel.id), "words": dict(sorted(exact.items(), key=lambda kv: kv[0].lower()))}
        review_file = {"scanned": dates_file["scanned"], "channel_id": dates_file["channel_id"],
                       "note": "Words without an entry-format message. Each has up to 3 of the earliest messages that mention it.",
                       "words": review, "never_mentioned": missing}
        ok1 = self.dict_manager.github.create_or_update_file(
            "Word_Dates.json", json.dumps(dates_file, indent=1, ensure_ascii=False),
            f"Scan channel history: exact dates for {len(exact)} words")
        ok2 = self.dict_manager.github.create_or_update_file(
            "Word_Dates_Review.json", json.dumps(review_file, indent=1, ensure_ascii=False),
            f"Scan channel history: {len(review)} words to review [skip ci]")
        await status.edit(content=(
            f"{'✅' if ok1 and ok2 else '⚠️'} Scanned {count:,} messages.\n"
            f"• Exact dates saved: **{sum(t in exact for t in all_terms)}** of {len(all_terms)} words\n"
            f"• Only mentioned (saved for review): **{len(review)}**\n"
            f"• Never found: **{len(missing)}**"
            + ("" if ok1 and ok2 else "\nSaving to GitHub failed for at least one file, check the bot log.")))

    @scan_history.error
    async def scan_history_error(self, ctx: commands.Context, error):
        if isinstance(error, commands.MissingPermissions):
            await ctx.send("Only server admins (Manage Server permission) can run `!scanhistory`.")
        else:
            logger.error(f"!scanhistory failed: {error}")
            await ctx.send(f"❌ The scan failed: {error}")

    @commands.command(name='findmissing')
    @admin_only()
    async def find_missing(self, ctx: commands.Context):
        """Admins only. Lists messages from before Sep 1, 2025 that look like a word being defined,
        where that word is in neither the dictionary nor the Zoogliography (so it may have been missed).

        Two kinds of match, saved to Missed_Entries.json in the dictionary repo:
          - "entry": the proper format, "word (pos) - definition"
          - "loose": "word - definition" (1 to 4 words before the dash), which older posts often used.
            These are less certain and may include ordinary chat.
        Only the earliest message per word is kept. Dates are Central time. No authors are saved."""
        import json
        from zoneinfo import ZoneInfo
        content = self.dict_manager.get_dictionary_content(self.dict_manager.find_latest_version())
        if not content:
            await ctx.send("❌ Couldn't read the dictionary, so the search didn't start.")
            return
        known = set()
        for term in [e.term for e in parse_dictionary_entries(content)] + self.dict_manager.get_zoogs():
            for part in re.split(r"\s*/\s*", term):
                if part.strip():
                    known.add(part.strip().lower())
        loose_re = re.compile(r"^([^\s\-–—:][^\n]{0,40}?)\s+[-–—]\s+(\S.{2,})")
        central = ZoneInfo("America/Chicago")
        found = {}
        status = await ctx.send("🔎 Looking for missed words before Sep 2025…")
        cutoff = datetime(2025, 9, 1, tzinfo=timezone.utc)
        count = 0
        async for msg in ctx.channel.history(limit=None, oldest_first=True, before=cutoff):
            count += 1
            text = (msg.content or "").strip()
            if msg.author.bot or not text or text.startswith(("!", "zoog:", "dezoog:", "http")):
                continue
            first_line = text.split("\n", 1)[0].strip().strip("*_")
            parsed = parse_message_as_entry(text)
            if parsed:
                word, kind = parsed.term.strip(), "entry"
            else:
                m = loose_re.match(first_line)
                if not m or len(m.group(1).split()) > 4:
                    continue
                word, kind = m.group(1).strip().strip('"*_'), "loose"
            parts = [p.strip().lower() for p in re.split(r"\s*/\s*", word) if p.strip()]
            if not parts or any(p in known for p in parts) or word.lower() in found:
                continue
            found[word.lower()] = {
                "word": word,
                "kind": kind,
                "when_ct": msg.created_at.astimezone(central).strftime("%b %d, %Y %I:%M %p CT"),
                "link": msg.jump_url,
                "message": text[:300],
            }
        results = list(found.values())   # already oldest first
        out = {"note": "Possible missed words: messages before Sep 1, 2025 that look like a definition, for a word that is "
                       "in neither the dictionary nor the Zoogliography. 'entry' = proper format, 'loose' = 'word - definition'.",
               "entry": [r for r in results if r["kind"] == "entry"],
               "loose": [r for r in results if r["kind"] == "loose"]}
        for group in ("entry", "loose"):
            for r in out[group]:
                r.pop("kind")
        ok = self.dict_manager.github.create_or_update_file(
            "Missed_Entries.json", json.dumps(out, indent=1, ensure_ascii=False),
            f"Find missed words: {len(out['entry'])} entry-format, {len(out['loose'])} loose [skip ci]")
        await status.edit(content=(
            f"{'✅' if ok else '⚠️'} Checked {count:,} messages before Sep 2025.\n"
            f"• Proper entries not in the dictionary or Zoogliography: **{len(out['entry'])}**\n"
            f"• \"word - definition\" posts not in either: **{len(out['loose'])}**\n"
            + ("Saved to `Missed_Entries.json`." if ok else "Saving to GitHub failed, check the bot log.")))

    @find_missing.error
    async def find_missing_error(self, ctx: commands.Context, error):
        if isinstance(error, commands.MissingPermissions):
            await ctx.send("Only server admins (Manage Server permission) can run `!findmissing`.")
        else:
            logger.error(f"!findmissing failed: {error}")
            await ctx.send(f"❌ The search failed: {error}")

    @commands.command(name='findlinks')
    @admin_only()
    async def find_links(self, ctx: commands.Context):
        """Admins only, meant to be run once. Finds the Discord message that coined each word posted since
        Sep 1, 2025 that has no saved message yet, so its wiki page can link to it.

        Saves Message_Links.json (word -> message id) to the dictionary repo. This is a separate file from
        Entry_Messages.json on purpose: editing one of these old messages does NOT change the entry, so
        fixes made since then can't be undone by accident. The earliest matching message wins.
        Running it again keeps the links it already found and looks for the rest."""
        import json
        if ctx.channel.id != NUDGE_CHANNEL_ID:
            await ctx.send("Run `!findlinks` in the dictionary channel, because that's the channel it reads.")
            return
        github = self.dict_manager.github
        content = self.dict_manager.get_dictionary_content(self.dict_manager.find_latest_version())
        if not content:
            await ctx.send("❌ Couldn't read the dictionary, so the search didn't start.")
            return
        status = await ctx.send("🔎 Looking for each word's original message since Sep 2025…")

        def plain(text):   # ignores punctuation, spaces and capital letters
            return re.sub(r"[\W_]+", "", text).lower()

        spelling_to_term, plain_to_terms = {}, {}
        for e in parse_dictionary_entries(content):
            for part in [e.term] + re.split(r"\s+/\s+", e.term):
                if part.strip():
                    spelling_to_term.setdefault(part.strip().lower(), e.term)
                    if plain(part):
                        plain_to_terms.setdefault(plain(part), set()).add(e.term)
        # Words renamed later: the old name (as it was first posted) leads to the current one.
        renamed = {}
        for c in github.list_commits():
            m = re.search(r"renamed? '(.+)' to '(.+)'", c["commit"]["message"])
            if m:
                renamed.setdefault(m.group(1).strip().lower(), m.group(2).strip().lower())

        def find_term(word):
            name = word.strip().lower()
            for _ in range(20):   # a word can be renamed more than once
                if name in spelling_to_term:
                    return spelling_to_term[name]
                if name not in renamed:
                    break
                name = renamed[name]
            close = plain_to_terms.get(plain(name), set())
            return next(iter(close)) if len(close) == 1 else None

        old_dates = self._read_saved_json("Word_Dates.json").get("words") or {}
        linked = {t.lower() for t, info in old_dates.items() if info.get("message_id")}
        linked |= {t.lower() for t in self._read_saved_json("Entry_Messages.json").values()}
        links = dict(self._read_saved_json("Message_Links.json").get("words") or {})
        linked |= {t.lower() for t in links}
        before = len(links)

        count = 0
        async for msg in ctx.channel.history(limit=None, oldest_first=True, after=datetime(2025, 9, 1, tzinfo=timezone.utc)):
            count += 1
            if count % 2000 == 0:
                await status.edit(content=f"🔎 Looking for each word's original message… {count:,} messages so far.")
            if msg.author.bot or not msg.content:
                continue
            parsed = parse_message_as_entry(msg.content)
            term = find_term(parsed.term) if parsed else None
            if term and term.lower() not in linked:
                links[term] = str(msg.id)
                linked.add(term.lower())

        found = len(links) - before
        all_terms = {e.term.lower() for e in parse_dictionary_entries(content)}
        missing = len(all_terms - linked)
        ok = True
        if found:
            out = {"note": "Made by !findlinks: the Discord message that coined each word, for the link on its wiki page. "
                           "Editing these messages does not change the entry.",
                   "channel_id": str(ctx.channel.id),
                   "words": dict(sorted(links.items(), key=lambda kv: kv[0].lower()))}
            ok = github.create_or_update_file("Message_Links.json", json.dumps(out, indent=1, ensure_ascii=False),
                                              f"Find original messages for {found} words")
        await status.edit(content=(
            f"{'✅' if ok else '⚠️'} Read {count:,} messages since Sep 2025.\n"
            f"• New links found: **{found}**\n"
            f"• Words still without a link: **{missing}**"
            + ("" if ok else "\nSaving to GitHub failed, so nothing was kept. Check the bot log.")))

    @find_links.error
    async def find_links_error(self, ctx: commands.Context, error):
        if isinstance(error, commands.MissingPermissions):
            await ctx.send("Only server admins (Manage Server permission) can run `!findlinks`.")
        else:
            logger.error(f"!findlinks failed: {error}")
            await ctx.send(f"❌ The search failed: {error}")

    @commands.command(name='testmilestone')
    @admin_only()
    async def test_milestone(self, ctx: commands.Context):
        """Admins only. Previews the celebrations with a random word: the text reply for every 100th word,
        the gold image for every 500th, and the streak reply for every 25th day in a row. Nothing is saved."""
        import random
        from .milestones import milestone_message, streak_message, BIG_MILESTONE_STEP, MILESTONE_STEP
        from .main import get_word_counts
        entries = self.dict_manager.get_all_entries(self.dict_manager.find_latest_version())
        if not entries:
            await ctx.send("❌ Couldn't read the dictionary.")
            return
        sample = random.choice(entries)
        total = len(entries)
        normal = (total // MILESTONE_STEP + 1) * MILESTONE_STEP
        if normal % BIG_MILESTONE_STEP == 0:
            normal += MILESTONE_STEP
        big = (total // BIG_MILESTONE_STEP + 1) * BIG_MILESTONE_STEP
        last_real = total // MILESTONE_STEP * MILESTONE_STEP   # pretend milestones use the pace of the last real one
        text, _ = milestone_message(normal, sample.term, pace_from=last_real)
        await ctx.reply(f"**Test previews** (as if '{sample.term}' were word {normal:,}, then word {big:,}, then the newest word of the streak; "
                        f"the first two use the stats of the real {last_real:,} milestone):", mention_author=False)
        await ctx.send(text)
        _, image = milestone_message(big, sample.term, pace_from=last_real)
        await ctx.send(file=image)
        counts = await asyncio.to_thread(get_word_counts)   # takes a while, so the bot keeps answering meanwhile
        last_day = datetime.strptime(max(counts), "%Y-%m-%d").date()
        await ctx.send(streak_message(sample.term, counts, last_day, preview=True))

    @test_milestone.error
    async def test_milestone_error(self, ctx: commands.Context, error):
        if isinstance(error, commands.MissingPermissions):
            await ctx.send("Only server admins (Manage Server permission) can run `!testmilestone`.")
        else:
            logger.error(f"!testmilestone failed: {error}")
            await ctx.send(f"❌ The test failed: {error}")

    @commands.command(name='getversion')
    async def get_version(self, ctx: commands.Context):
        """Sends the current dictionary file to the channel."""
        version = self.dict_manager.find_latest_version()
        content = self.dict_manager.get_dictionary_content(version)
        if content:
            await ctx.send(f"📖 Sending the current dictionary ({version})")
            filename = self.dict_manager.get_filename(version)
            temp_filepath = f"/tmp/{filename}"
            with open(temp_filepath, "w", encoding="utf-8") as f:
                f.write(content)
            await ctx.send(file=discord.File(temp_filepath))
            os.remove(temp_filepath)
        else:
            await ctx.send("Could not get the dictionary file.")

    @commands.command(name='getzoogs', aliases=['zoogliography'])
    async def get_zoog_file(self, ctx: commands.Context):
        """Sends the current Zoogliography file (zoogs, autozoogs, metazoogs and rejected ones) to the channel."""
        content = self.dict_manager.github.get_file_content("Zoogliography.txt")
        if content:
            await ctx.send("📖 Sending the current Zoogliography",
                           file=discord.File(BytesIO(content.encode("utf-8")), filename="Zoogliography.txt"))
        else:
            await ctx.send("Could not get the Zoogliography file.")

    @commands.command(name='stats')
    async def show_stats(self, ctx: commands.Context):
        """Displays dictionary statistics."""
        latest = self.dict_manager.find_latest_version()
        content = self.dict_manager.get_dictionary_content(latest)

        if not content:
            await ctx.send("No dictionary file found to get stats from.")
            return

        entry_count = count_dictionary_entries(content)
        size_kb = round(len(content.encode('utf-8')) / 1024, 1)

        cdt = pytz.timezone('America/Chicago')
        now = datetime.now(cdt)
        formatted_datetime = now.strftime("%B %d, %Y %I:%M %p CT")

        stats_msg = f"""📊 **Unicyclist Dictionary Statistics** as of {formatted_datetime}:

**Latest Version:** {latest}
**Dictionary Entries:** {entry_count:,}
**File Size:** {size_kb} KB
**For more stats, see the website:** https://cyclexicon.is-cool.dev/"""

        await ctx.send(stats_msg)

    @commands.command(name='random')
    async def show_random_entry(self, ctx: commands.Context, arg: str = ""):
        """Displays a random dictionary entry, or a random zoog with `!random zoog`."""
        if arg.strip().lower() == "zoog":
            zoogs = self.dict_manager.get_zoogs()
            if not zoogs:
                await ctx.send("No zoogs found in the Zoogliography.")
                return
            await ctx.send(f"🎲 {random.choice(zoogs)}")
            return

        latest = self.dict_manager.find_latest_version()
        entries = self.dict_manager.get_all_entries(latest)

        if not entries:
            await ctx.send("No entries found in the dictionary.")
            return

        random_entry = random.choice(entries)
        result = random_entry.to_string()

        # Clean up display of complex entries for Discord
        if result.startswith("---------------------------------------------"):
            lines = result.split('\n')
            clean_lines = [line for line in lines if not line.strip().startswith("---------------------------------------------")]
            result = '\n'.join(clean_lines).strip()

        await ctx.send(f"{result}")

    @commands.command(name='streak')
    async def show_streak(self, ctx: commands.Context):
        """Shows the current consecutive-day word streak (Central time)."""
        from .main import get_word_days, compute_active_streak, CENTRAL
        word_days = get_word_days()
        streak = compute_active_streak(word_days)  # counts days ending yesterday
        today_str = datetime.now(CENTRAL).strftime("%Y-%m-%d")
        added_today = today_str in word_days
        if added_today:
            streak += 1

        if streak < 1:
            await ctx.send("🔥 No active streak. Add a word today to start one!")
        else:
            status = "a word was added today" if added_today else "no word yet today"
            await ctx.send(f"🔥 Current streak: **{streak}** day{'s' if streak != 1 else ''} ({status}).")

    @commands.command(name='search')
    async def search_entries(self, ctx: commands.Context, *, query: str):
        """Searches for dictionary entries by term or definition.
        Usage: 
        !search <query> - search terms only (default)
        !search -d <query> - search definitions only  
        !search -a <query> - search both terms and definitions
        """
        # Parse flags
        search_terms = True
        search_definitions = False
        
        if query.startswith('-d '):
            search_terms = False
            search_definitions = True
            query = query[3:]
        elif query.startswith('-a '):
            search_terms = True
            search_definitions = True
            query = query[3:]
        
        latest = self.dict_manager.find_latest_version()
        content = self.dict_manager.get_dictionary_content(latest)
        
        if not content:
            await ctx.send("No dictionary content found.")
            return
        
        if "-----DICTIONARY PROPER-----" not in content:
            await ctx.send("Dictionary format not recognized.")
            return
        
        dict_section = content.split("-----DICTIONARY PROPER-----", 1)[1]
        
        # Just search every line that looks like it has a dictionary entry
        matches = []
        lines = dict_section.split('\n')
        
        for line in lines:
            stripped = line.strip()
            if not stripped or stripped.startswith('-----'):
                continue
                
            # Check if this line looks like a dictionary entry
            if ('(' in stripped and ')' in stripped) and (stripped.startswith('-') or ' - ' in stripped or stripped.endswith(')')):
                # Extract the term from this line
                term = self._extract_term_from_line(stripped)
                
                if search_terms and not search_definitions:
                    # Term search only
                    if term and query.lower() in term.lower():
                        matches.append(stripped)
                elif search_definitions and not search_terms:
                    # Definition search only
                    if ' - ' in stripped:
                        definition = stripped.split(' - ', 1)[1]
                        if query.lower() in definition.lower():
                            matches.append(stripped)
                else:
                    # Search both
                    if query.lower() in stripped.lower():
                        matches.append(stripped)
        
        if not matches:
            search_type = "definitions" if not search_terms else "terms" if not search_definitions else "terms and definitions"
            await ctx.send(f"🔍 No matches found for '{query}' in {search_type}.")
            return
        
        # Format results
        if len(matches) > 5:
            result_intro = f"🔍 Found {len(matches)} matches for '{query}' (showing first 5):\n\n"
            shown_matches = matches[:5]
        else:
            result_intro = f"🔍 Found {len(matches)} match{'es' if len(matches) > 1 else ''} for '{query}':\n\n"
            shown_matches = matches
        
        match_strings = [f"```{match}```" for match in shown_matches]
        result = result_intro + "\n\n".join(match_strings)
        
        if len(matches) > 5:
            result += f"\n\n...and {len(matches)-5} more"
        
        if len(result) > 2000:
            result = result[:1950] + "...\n*Message truncated*"
        
        await ctx.send(result)
    
    def _extract_term_from_line(self, line: str) -> str:
        """Extract term from a single line."""
        # Handle bullet points
        if line.strip().startswith('- '):
            line = line.strip()[2:]
        
        # Find everything before the first opening parenthesis
        if '(' in line:
            term_part = line.split('(')[0].strip()
            return term_part.strip()
        
        return ""

    @commands.command(name='debug_search')
    async def debug_search(self, ctx: commands.Context, *, query: str):
        """Debug search to see what terms are being extracted."""
        latest = self.dict_manager.find_latest_version()
        content = self.dict_manager.get_dictionary_content(latest)
        
        if "-----DICTIONARY PROPER-----" not in content:
            await ctx.send("Dictionary format not recognized.")
            return
        
        dict_section = content.split("-----DICTIONARY PROPER-----", 1)[1]
        
        # Find entries that might contain the query and show what terms are extracted
        debug_info = []
        lines = dict_section.split('\n')
        current_entry = []
        
        for line in lines:
            stripped = line.strip()
            
            if stripped.startswith('-----') and len(stripped) > 10:
                if current_entry:
                    entry_text = '\n'.join(current_entry)
                    if query.lower() in entry_text.lower():
                        extracted_term = self._extract_term_from_text(entry_text)
                        debug_info.append(f"Entry: {entry_text[:100]}...")
                        debug_info.append(f"Extracted term: '{extracted_term}'")
                        debug_info.append("---")
                    current_entry = []
                current_entry = [line]
            elif current_entry:
                current_entry.append(line)
            elif stripped and query.lower() in stripped.lower():
                extracted_term = self._extract_term_from_text(stripped)
                debug_info.append(f"Simple entry: {stripped}")
                debug_info.append(f"Extracted term: '{extracted_term}'")
                debug_info.append("---")
        
        if current_entry:
            entry_text = '\n'.join(current_entry)
            if query.lower() in entry_text.lower():
                extracted_term = self._extract_term_from_text(entry_text)
                debug_info.append(f"Entry: {entry_text[:100]}...")
                debug_info.append(f"Extracted term: '{extracted_term}'")
        
        if debug_info:
            result = "\n".join(debug_info)
            if len(result) > 1900:
                result = result[:1900] + "..."
            await ctx.send(f"```{result}```")
        else:
            await ctx.send(f"No entries found containing '{query}'")
        
    @commands.command(name='help')
    async def send_help_message(self, ctx: commands.Context):
        """Sends the help message for the bot."""
        help_msg = """📖 **Dictionary Bot Commands:**
Statistics and data viz: https://cyclexicon.is-cool.dev/

`!getversion` - Download the current dictionary file
`!getzoogs` or `!zoogliography` - Download the current Zoogliography file
`!stats` - Show dictionary statistics
`!random` - Show a random dictionary entry
`!random zoog` - Show a random zoog
`!streak` - Show the current word streak
`!search <query>` - Search for terms containing the query
`!search -d <query>` - Search definitions only
`!search -a <query>` - Search both terms and definitions
`!wordcloud [filter] [num] [-d]` - Generate word cloud (default 100 terms, -d for full definitions, filter optional)
`!letterheatmap [-i]` - Letter frequency heatmap (all letters or -i for initial only)
`!help` - Show this help message

📝 **Add a word** (only the first line is required):
```
word (n.) - definition
Ex: a sentence using it
+ a second meaning
(v.) - a meaning as another part of speech
Etym: where it came from
Pron: /how it sounds/
Syn: a synonym
Ant: an antonym
Derived: a word made from it
See also: a related word
```
Each extra goes on its own line, and full names like `Etymology:` work too. `Ex:` belongs to the meaning above it.

💬 **Add to a word that already exists:** reply to the message that coined it with any of those extra lines.
• `Ex:` goes under the last meaning, or use `Ex 2:` for meaning 2.
• `Etym:` and `Pron:` only work if the word has none yet.
• ✅ means it was added. Nothing already there is changed or deleted.
• Edit your reply to change what it added, or delete it to undo it.

💭 **Words without a definition yet:** `zoog: word` saves one, and `dezoog: word` removes it.
Join related zoogs with ` / `. `dezoog:` removes one piece, or the whole line if all are given."""
        await ctx.send(help_msg)

    @commands.command(name='nudge', hidden=True)
    async def toggle_nudge(self, ctx: commands.Context):
        """Turns the daily streak nudge on or off."""
        from .main import load_nudge_state, save_nudge_state
        state = load_nudge_state()
        state["enabled"] = not state.get("enabled", True)
        save_nudge_state(state)
        await ctx.send(f"🔔 Streak nudges are now {'ON' if state['enabled'] else 'OFF'}.")

    @commands.command(name='autozoog', hidden=True)
    @admin_only(also=AUTOZOOG_IDS)
    @commands.max_concurrency(1, wait=True)   # one at a time, so two people can't save over each other
    async def new_autozoog(self, ctx: commands.Context, *args):
        """Admins and the people in AUTOZOOG_IDS (config.py) only. Makes a new autozoog, adds it to the Zoogliography, and sends it. Not listed in !help.
        There are three kinds, named by where the spelling comes from:
        !autozoog unicyclist - learns it from the dictionary (plain !autozoog does the same)
        !autozoog english - learns it from real English words
        !autozoog zoog - learns it from every zoog except metazoogs (the result is a metazoog)
        !autozoog zoog authentic rejected - only from those categories: authentic, unicyclist, custom-unicyclist,
            english, custom-english, custom (both custom ones), rejected, meta
        Unicyclist and English each have a list in the Zoogliography, plus a custom list for words made with custom
        letters or overlap. Metazoogs have one list.
        !autozoog wheel - the word has to include those letters, anywhere in it
        !autozoog 9 - the word has to be exactly 9 letters long
        !autozoog -2 - looks 2 letters back instead of 4 (0 to 6; lower is stranger, higher is closer to real words)
        !autozoog wheel 9 -2 - all of them, in any order (with any kind). A kind's name can still be the letters: !autozoog unicyclist zoog"""
        args = [a.lower() for a in args]
        kind = next((a for a in args if a in KINDS), None)   # the first one is the kind; any later one is a category or letters
        if kind:
            args.remove(kind)
        kind = kind or "unicyclist"
        categories = []
        if kind == "zoog":
            groups = {**{name: [name] for name in self.dict_manager.ZOOG_CATEGORIES}, "custom": ["custom-unicyclist", "custom-english"]}
            categories = [name for a in args if a in groups for name in groups[a]]
            args = [a for a in args if a not in groups]
        numbers = [a for a in args if re.fullmatch(r"[0-9]+", a)]
        overlaps = [a for a in args if re.fullmatch(r"-[0-6]", a)]
        others = [a for a in args if a not in numbers and a not in overlaps]
        if len(numbers) > 1 or len(overlaps) > 1 or len(others) > 1 or (others and not re.fullmatch(r"[a-z]{1,15}", others[0])):
            await ctx.send("❌ Use `!autozoog [unicyclist, english or zoog] [letters] [length] [-overlap]`, like `!autozoog english wheel 9 -3`. All are optional. "
                           "The letters can only be A to Z, with no spaces, up to 15 of them. The overlap can be -0 to -6 (normally -4).\n"
                           "After `zoog` you can pick which zoogs to use: authentic, unicyclist, custom-unicyclist, english, custom-english, custom, rejected, meta.")
            return
        letters = others[0] if others else ""
        length = int(numbers[0]) if numbers else None
        memory = int(overlaps[0][1:]) if overlaps else MEMORY
        shortest = max(4, len(letters) + 1)
        if length is not None and not shortest <= length <= 23:
            await ctx.send(f"❌ The length has to be from {shortest} to 23" + (f" with '{letters}' in the word." if letters else "."))
            return
        async with ctx.typing():
            words = self.dict_manager.autozoog_taken_words()
            if words is None:
                await ctx.send(f"❌ Couldn't make an autozoog: {self.dict_manager.zoog_error}")
                return
            spellings, taken, zoogs = words
            if kind == "zoog":
                chosen = categories or [name for name in zoogs if name != "meta"]
                spellings = list(dict.fromkeys(z for name in zoogs if name in chosen for z in zoogs[name]))
                if not spellings:
                    await ctx.send("❌ There are no zoogs in that category yet.")
                    return
            entries_text = None if kind == "english" else dictionary_text(spellings)
            # in the background, so the bot can keep answering other messages meanwhile
            word = await asyncio.to_thread(make_autozoog, taken, letters, length, memory, entries_text)
            if not word:
                await ctx.send("❌ Every guess was too long or too close to an existing word. Try again"
                               + (", or change the options." if args else "."))
                return
            chain = await asyncio.to_thread(autozoog_chain, word, letters, memory, entries_text)   # which words its letters came from
            custom = bool(letters) or memory != MEMORY   # a different length alone does not count as custom
            for wait in (2, 4, None):
                saved = self.dict_manager.save_autozoog(word, kind, custom)
                # 409/422 = the file changed at the same moment, so read it again and retry
                if saved or wait is None or self.dict_manager.github.last_status not in (409, 422):
                    break
                await asyncio.sleep(wait)
        if saved:
            await ctx.send(f"📚 **{show(word)}**\n{chain}")
        else:
            await ctx.send(f"📚 **{show(word)}**\n{chain}\n⚠️ It wasn't added to the Zoogliography: {self.dict_manager.zoog_error}")

    def _random_command(self, is_admin: bool, in_dictionary_channel: bool) -> str:
        """Picks a public command and gives it random options. Admin commands can come up too, but only when an
        admin is asking. !nudge, !testmilestone and the debug commands are left out on purpose."""
        # Bigger number = picked more often. The ones without options are rarer, since they always look the same.
        chances = {"random": 4, "search": 4, "wordcloud": 4, "letterheatmap": 4,
                   "getversion": 1, "getzoogs": 1, "stats": 1, "streak": 1, "alphabarchart": 1, "help": 1}
        if is_admin:
            chances["autozoog"] = 2
            if in_dictionary_channel:   # these read whichever channel they're used in, so only the right one counts
                chances.update({"scanhistory": 0.25, "findmissing": 0.25, "findlinks": 0.25})
        # These give (nearly) the same answer again, so each can only come up once every few hours
        same_answer = {"letterheatmap", "getversion", "getzoogs", "stats", "streak", "alphabarchart", "help", "scanhistory", "findmissing", "findlinks"}
        now = datetime.now(timezone.utc)
        for used, when in self.roulette_last_used.items():
            if (now - when).total_seconds() < ROULETTE_REPEAT_HOURS * 3600:
                chances.pop(used, None)
        name = random.choices(list(chances), weights=list(chances.values()))[0]
        if name in same_answer:
            self.roulette_last_used[name] = now
        if name == "random":
            return random.choice(["!random", "!random zoog"])
        if name == "letterheatmap":
            return random.choice(["!letterheatmap", "!letterheatmap -i"])
        if name not in ("search", "wordcloud", "autozoog"):
            return f"!{name}"

        # Search text comes from a random entry, so there is always something to find
        entries = self.dict_manager.get_all_entries(self.dict_manager.find_latest_version())
        entry = random.choice(entries) if entries else None

        def fragment(text):
            """2 to 5 letters in a row from a random word in the text, never the whole word."""
            word = random.choice(re.findall(r"[A-Za-z]{3,}", text) or ["unicycle"])
            size = random.randint(2, min(5, len(word) - 1))
            start = random.randint(0, len(word) - size)
            return word[start:start + size].lower()

        piece = fragment(entry.term if entry else "")

        if name == "autozoog":
            parts = ["!autozoog", random.choice(["unicyclist", "english", "zoog"])]
            if parts[1] == "zoog" and random.random() < 0.5:
                parts.append(random.choice(["authentic", "unicyclist", "english", "custom", "rejected"]))
            if random.random() < 0.5:
                parts.append(piece)
            if random.random() < 0.3:
                parts.append(str(random.randint(7, 14)))
            if random.random() < 0.3:
                parts.append(f"-{random.randint(0, 5)}")
            return " ".join(parts)

        if name == "wordcloud":
            parts = ["!wordcloud"]
            if random.random() < 0.5:
                parts.append(piece)
            parts.append(str(random.randint(10, 300)))
            if random.random() < 0.3:
                parts.append("-d")
            return " ".join(parts)

        flag = random.choice(["", "-d ", "-a "])
        if flag and entry:
            piece = fragment(entry.to_string().partition(" - ")[2])
        return f"!search {flag}{piece}"

    @commands.command(name='roulette', hidden=True)
    @commands.max_concurrency(1, wait=True)   # one at a time, since the charts are heavy
    async def roulette(self, ctx: commands.Context):
        """The bot types a random command with random options, then answers it itself. Not listed in !help."""
        typed = await ctx.send(self._random_command(is_admin=is_bot_admin(ctx),
                                                    in_dictionary_channel=ctx.channel.id == NUDGE_CHANNEL_ID))
        # Run it as the person who asked, so the admin check looks at them and not at the bot
        typed.author = ctx.author
        # The bot normally ignores its own messages, so hand this one to the command system directly
        await self.bot.invoke(await self.bot.get_context(typed))

    @commands.command(name='debug')
    async def debug_bot(self, ctx: commands.Context):
        """Debug command to check bot connectivity and GitHub access."""
        debug_msg = "🔧 **Bot Debug Information:**\n\n"
        
        # Test GitHub connection
        debug_msg += "**GitHub API Test:**\n"
        try:
            connection_ok = self.dict_manager.github.test_connection()
            if connection_ok:
                debug_msg += "✅ GitHub API connection successful\n"
            else:
                debug_msg += "❌ GitHub API connection failed\n"
        except Exception as e:
            debug_msg += f"❌ GitHub API connection error: {str(e)}\n"
        
        debug_msg += "\n**Repository Files:**\n"
        try:
            files = self.dict_manager.github.list_dictionary_files()
            if files:
                debug_msg += f"✅ Found {len(files)} dictionary files:\n"
                for file in files[:10]:  # Show first 10 files
                    debug_msg += f"  • {file}\n"
                if len(files) > 10:
                    debug_msg += f"  ... and {len(files) - 10} more\n"
            else:
                debug_msg += "❌ No dictionary files found\n"
        except Exception as e:
            debug_msg += f"❌ Error listing files: {str(e)}\n"
        
        debug_msg += "\n**Version Detection:**\n"
        try:
            latest_version = self.dict_manager.find_latest_version()
            debug_msg += f"✅ Latest version detected: {latest_version}\n"
            
            # Try to get content for this version
            content = self.dict_manager.get_dictionary_content(latest_version)
            if content:
                debug_msg += f"✅ Successfully loaded content ({len(content)} chars)\n"
                
                # Check corpus
                corpus = self.dict_manager.get_all_corpus(latest_version)
                debug_msg += f"✅ Corpus loaded: {len(corpus)} terms\n"
            else:
                debug_msg += "❌ Failed to load dictionary content\n"
                
        except Exception as e:
            debug_msg += f"❌ Error detecting version: {str(e)}\n"
        
        # Environment check
        debug_msg += "\n**Environment:**\n"
        import os
        github_token_set = bool(os.environ.get('YOUR_GITHUB_PAT'))
        discord_token_set = bool(os.environ.get('DISCORD_TOKEN'))
        
        debug_msg += f"{'✅' if github_token_set else '❌'} GitHub token set: {github_token_set}\n"
        debug_msg += f"{'✅' if discord_token_set else '❌'} Discord token set: {discord_token_set}\n"
        
        # If message is too long, split it
        if len(debug_msg) > 2000:
            # Send in parts
            parts = [debug_msg[i:i+1900] for i in range(0, len(debug_msg), 1900)]
            for i, part in enumerate(parts):
                if i == 0:
                    await ctx.send(part)
                else:
                    await ctx.send(f"**Debug Info (continued {i+1}):**\n{part}")
        else:
            await ctx.send(debug_msg)

    
    @commands.command(name='wordcloud')
    async def generate_wordcloud(self, ctx: commands.Context, *args):
        """Generates a word cloud from random dictionary terms.
        Usage: 
        !wordcloud [filter] [num_words] [-d] 
        - filter: only include terms containing this string (optional)
        - num_words: number of terms to include (default 100, max = dictionary size)
        - -d: include full definitions in word cloud (can be anywhere)
        
        Examples:
        !wordcloud 50 - 50 random terms
        !wordcloud uni 30 - 30 terms containing "uni"
        !wordcloud -d wheel 20 - 20 terms with "wheel", including definitions
        !wordcloud wheel -d 20 - same as above
        """
        await ctx.send("🎨 Generating word cloud...")
        
        try:
            # Parse arguments
            include_definitions = '-d' in args
            
            # Filter out the -d flag from args
            filtered_args = [arg for arg in args if arg != '-d']
            
            # Default values
            filter_str = None
            num_words = 100  # Default to 100
            
            # Parse remaining arguments
            # Look for numbers and strings
            for arg in filtered_args:
                if arg.isdigit():
                    num_words = int(arg)
                else:
                    filter_str = arg
            
            latest = self.dict_manager.find_latest_version()
            
            if include_definitions:
                # Get full entries
                entries = self.dict_manager.get_all_entries(latest)
                
                if not entries:
                    await ctx.send("No entries found in the dictionary.")
                    return
                
                # Filter entries if filter_str provided
                if filter_str:
                    filtered_entries = [e for e in entries if filter_str.lower() in e.term.lower()]
                    if not filtered_entries:
                        await ctx.send(f"No entries found containing '{filter_str}'.")
                        return
                    entries = filtered_entries
                
                # Limit to available entries only (no artificial cap)
                num_words = min(num_words, len(entries))
                
                # Get random sample of entries
                selected_entries = random.sample(entries, num_words)
                
                # Build text from full entries using to_string() method
                text_items = []
                for entry in selected_entries:
                    # Get the full entry string and clean it up
                    entry_text = entry.to_string()
                    # Remove separator lines
                    entry_text = entry_text.replace('-' * 45, '').strip()
                    # Replace newlines with spaces and collapse multiple spaces
                    entry_text = ' '.join(entry_text.split())
                    # Replace spaces with underscores to keep as single token
                    text_items.append(entry_text.replace(' ', '_'))
                
            else:
                # Just use terms, no definitions
                terms = [e.term for e in self.dict_manager.get_all_entries(latest)]
                
                if not terms:
                    await ctx.send("No terms found in the dictionary.")
                    return
                
                # Filter terms if filter_str provided
                if filter_str:
                    filtered_terms = [term for term in terms if filter_str.lower() in term.lower()]
                    if not filtered_terms:
                        await ctx.send(f"No terms found containing '{filter_str}'.")
                        return
                    terms = filtered_terms
                
                # Limit to available terms only (no artificial cap)
                num_words = min(num_words, len(terms))
                
                # Get random sample of terms
                selected_terms = random.sample(terms, num_words)
                text_items = [term.replace(' ', '_') for term in selected_terms]
            
            text = ' '.join(text_items)
            
            # Generate word cloud with max_words set to num_words
            wordcloud = WordCloud(
                width=1200, 
                height=600,
                background_color='white',
                colormap='viridis',
                relative_scaling=0.5,
                min_font_size=6 if include_definitions else 10,
                max_words=num_words,  # Allow up to num_words to display
                regexp=r'\S+'  # This treats underscored phrases as single words
            ).generate(text)
            
            # Replace underscores back with spaces in the final image
            wordcloud_dict = wordcloud.words_
            cleaned_dict = {k.replace('_', ' '): v for k, v in wordcloud_dict.items()}
            
            wordcloud_final = WordCloud(
                width=1200, 
                height=600,
                background_color='white',
                colormap='viridis',
                relative_scaling=0.5,
                min_font_size=6 if include_definitions else 10,
                max_words=num_words  # Allow up to num_words to display
            ).generate_from_frequencies(cleaned_dict)
            
            # Create the plot
            plt.figure(figsize=(12, 6))
            plt.imshow(wordcloud_final, interpolation='bilinear')
            plt.axis('off')
            plt.tight_layout(pad=0)
            
            # Save to bytes buffer
            buffer = BytesIO()
            plt.savefig(buffer, format='png', dpi=150, bbox_inches='tight')
            buffer.seek(0)
            plt.close()
            
            # Build description message
            desc = f"☁️ Word cloud with {num_words} random "
            if filter_str:
                desc += f"terms containing '{filter_str}'"
            else:
                desc += "terms"
            if include_definitions:
                desc += " (with definitions)"
            desc += ":"
            
            # Send to Discord
            await ctx.send(desc, file=discord.File(buffer, 'wordcloud.png'))
            
        except Exception as e:
            logger.error(f"Error generating word cloud: {str(e)}")
            await ctx.send(f"❌ Error generating word cloud: {str(e)}")
    
    @commands.command(name='letterheatmap')
    async def generate_letter_heatmap(self, ctx: commands.Context, *args):
        """Generates a heatmap showing letter frequency in dictionary terms.
        Usage: 
        !letterheatmap [-i]
        - -i: count only initial letters of terms (default: all letters)
        
        Examples:
        !letterheatmap - all letters across all terms
        !letterheatmap -i - only first letters of terms
        """
        await ctx.send("📊 Generating letter distribution heatmap...")
        
        try:
            import numpy as np
            from collections import Counter
            
            # Check for -i flag
            initial_only = '-i' in args
            
            latest = self.dict_manager.find_latest_version()
            terms = [e.term for e in self.dict_manager.get_all_entries(latest)]
            
            if not terms:
                await ctx.send("No terms found in the dictionary.")
                return
            
            # Count letters
            letter_counts = Counter()
            
            if initial_only:
                # Count only first letters
                for term in terms:
                    first_char = term[0].upper()
                    if first_char.isalpha():
                        letter_counts[first_char] += 1
            else:
                # Count all letters in all terms
                for term in terms:
                    for char in term:
                        if char.isalpha():
                            letter_counts[char.upper()] += 1
            
            # Create alphabet array (A-Z)
            alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'
            counts = [letter_counts.get(letter, 0) for letter in alphabet]
            
            # Create heatmap (5 rows x 6 columns to fit 26 letters, last slot empty)
            heatmap_data = np.zeros((5, 6))
            for i, count in enumerate(counts):
                row = i // 6
                col = i % 6
                heatmap_data[row][col] = count
            
            # Create the plot
            fig, ax = plt.subplots(figsize=(12, 8))
            
            # Create heatmap
            im = ax.imshow(heatmap_data, cmap='YlOrRd', aspect='auto')
            
            # Add colorbar
            cbar = plt.colorbar(im, ax=ax)
            cbar.set_label('Frequency', rotation=270, labelpad=20)
            
            # Set up ticks and labels
            ax.set_xticks(np.arange(6))
            ax.set_yticks(np.arange(5))
            
            # Label with letters
            for i in range(26):
                row = i // 6
                col = i % 6
                ax.text(col, row, alphabet[i], ha="center", va="center", 
                       color="black", fontsize=16, fontweight='bold')
                # Add count below letter
                ax.text(col, row + 0.3, f"({counts[i]})", ha="center", va="center",
                       color="black", fontsize=10)
            
            # Remove tick labels
            ax.set_xticklabels([])
            ax.set_yticklabels([])
            
            # Title
            title = "Letter Distribution - " + ("Initial Letters Only" if initial_only else "All Letters")
            ax.set_title(title, fontsize=16, fontweight='bold', pad=20)
            
            # Add grid
            ax.set_xticks(np.arange(6) - 0.5, minor=True)
            ax.set_yticks(np.arange(5) - 0.5, minor=True)
            ax.grid(which="minor", color="white", linestyle='-', linewidth=2)
            
            plt.tight_layout()
            
            # Save to bytes buffer
            buffer = BytesIO()
            plt.savefig(buffer, format='png', dpi=150, bbox_inches='tight')
            buffer.seek(0)
            plt.close()
            
            # Build description
            total_count = sum(counts)
            most_common = max(letter_counts.items(), key=lambda x: x[1]) if letter_counts else ('?', 0)
            
            desc = f"📊 Letter Distribution Heatmap\n"
            desc += f"Mode: {'Initial letters only' if initial_only else 'All letters in all terms'}\n"
            desc += f"Total {'terms' if initial_only else 'letters'}: {total_count:,}\n"
            desc += f"Most common: **{most_common[0]}** ({most_common[1]:,} occurrences)"
            
            # Send to Discord
            await ctx.send(desc, file=discord.File(buffer, 'letter_heatmap.png'))
            
        except Exception as e:
            logger.error(f"Error generating letter heatmap: {str(e)}")
            await ctx.send(f"❌ Error generating letter heatmap: {str(e)}")

    @commands.command(name='alphabarchart')
    async def generate_alphabet_bar_chart(self, ctx: commands.Context):
        """Generates a bar chart showing how many terms start with each letter.
        Usage: !alphabarchart
        """
        await ctx.send("📊 Generating alphabet coverage chart...")
        
        try:
            from collections import Counter
            
            latest = self.dict_manager.find_latest_version()
            terms = [e.term for e in self.dict_manager.get_all_entries(latest)]
            
            if not terms:
                await ctx.send("No terms found in the dictionary.")
                return
            
            # Count first letters
            letter_counts = Counter()
            for term in terms:
                first_char = term[0].upper()
                if first_char.isalpha():
                    letter_counts[first_char] += 1
            
            # Create alphabet array (A-Z)
            alphabet = list('ABCDEFGHIJKLMNOPQRSTUVWXYZ')
            counts = [letter_counts.get(letter, 0) for letter in alphabet]
            
            # Create the bar chart
            fig, ax = plt.subplots(figsize=(14, 6))
            
            # Create bars with color gradient based on count
            bars = ax.bar(alphabet, counts, color='skyblue', edgecolor='black', linewidth=0.5)
            
            # Color bars based on count (gradient)
            max_count = max(counts) if counts else 1
            for bar, count in zip(bars, counts):
                # Color gradient from light to dark blue
                intensity = count / max_count if max_count > 0 else 0
                bar.set_color(plt.cm.Blues(0.3 + intensity * 0.7))
            
            # Add count labels on top of bars
            for i, (letter, count) in enumerate(zip(alphabet, counts)):
                if count > 0:
                    ax.text(i, count + max_count * 0.01, str(count), 
                           ha='center', va='bottom', fontsize=9, fontweight='bold')
            
            # Styling
            ax.set_xlabel('Letter', fontsize=12, fontweight='bold')
            ax.set_ylabel('Number of Terms', fontsize=12, fontweight='bold')
            ax.set_title('Alphabet Coverage - Terms Starting with Each Letter', 
                        fontsize=14, fontweight='bold', pad=20)
            ax.grid(axis='y', alpha=0.3, linestyle='--')
            ax.set_axisbelow(True)
            
            # Add statistics text box
            total_terms = len(terms)
            letters_with_terms = sum(1 for c in counts if c > 0)
            most_common = max(letter_counts.items(), key=lambda x: x[1]) if letter_counts else ('?', 0)
            least_common_letters = [letter for letter, count in zip(alphabet, counts) if count == 0]
            
            stats_text = f"Total Terms: {total_terms}\n"
            stats_text += f"Letters with Terms: {letters_with_terms}/26\n"
            stats_text += f"Most Common: {most_common[0]} ({most_common[1]} terms)"
            if least_common_letters:
                stats_text += f"\nMissing: {', '.join(least_common_letters)}"
            
            ax.text(0.98, 0.97, stats_text, transform=ax.transAxes,
                   fontsize=10, verticalalignment='top', horizontalalignment='right',
                   bbox=dict(boxstyle='round', facecolor='wheat', alpha=0.8))
            
            plt.tight_layout()
            
            # Save to bytes buffer
            buffer = BytesIO()
            plt.savefig(buffer, format='png', dpi=150, bbox_inches='tight')
            buffer.seek(0)
            plt.close()
            
            # Send to Discord
            await ctx.send(
                f"📊 Alphabet coverage for {total_terms} terms:",
                file=discord.File(buffer, 'alphabet_coverage.png')
            )
            
        except Exception as e:
            logger.error(f"Error generating alphabet bar chart: {str(e)}")
            await ctx.send(f"❌ Error generating alphabet bar chart: {str(e)}")
