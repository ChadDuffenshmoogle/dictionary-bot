# scripts/update_note.py
# Writes src/update_note.txt: a short line saying what the newest update was, shown as the bot's Discord status.
# Runs on GitHub during each deploy, not on the bot's server.
# Related files (what this file needs for certain things):
# - .github/workflows/fly-deploy.yml: runs this right before the bot is deployed.
# - src/main.py: shows the note after a restart (load_update_note), and holds the message lists watched below.
#
# How the text is picked:
# 1. A "Status: ..." line in a commit's description wins. Write it so it gives nothing away.
#    "Status: zoog" makes the bot show a zoog status instead of an update note.
# 2. If any message list changed, it only says which kind ("Added status messages"), never the wording.
# 3. Otherwise it uses the newest commit's title, unless the title could give something away.

import ast
import os
import re
import subprocess
import time

# What to call each message list. Any other list or text named ..._MESSAGES, ..._THANKS or ..._VERSIONS
# is called "bot messages".
KINDS = {
    "IDLE_ACTIVITIES": "status messages",
    "IDLE_LABELS": "status messages",
    "HOLIDAY_STATUSES": "status messages",
    "NUDGE_MESSAGES": "streak reminders",
    "EMERGENCY_VERSIONS": "streak reminders",
    "DRY_SPELL_MESSAGES": "dry-spell reminders",
    "DEZOOG_MESSAGES": "de-zoog messages",
    "SUGGESTION_THANKS": "de-zoog messages",
    "PONDERING_THANKS": "de-zoog messages",
    "CROSSWORD_MESSAGES": "crossword messages",
}
PLAIN_NOTE = "Updated the bot"
MAX_LENGTH = 60


def git(*args) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout


def message_lists(commit: str) -> dict:
    """{list name: (its code, how many texts are in it)} for every message list in src/ at that commit."""
    found = {}
    for path in git("ls-tree", "-r", "--name-only", commit, "src").split("\n"):
        if not path.endswith(".py"):
            continue
        for node in ast.parse(git("show", f"{commit}:{path}")).body:
            if not isinstance(node, ast.Assign) or not isinstance(node.targets[0], ast.Name):
                continue
            name = node.targets[0].id
            if name in KINDS or name.endswith(("_MESSAGES", "_THANKS", "_VERSIONS")):
                texts = [n for n in ast.walk(node.value) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
                found[name] = (ast.dump(node.value), len(texts))
    return found


def message_note(before: str, after: str) -> str:
    """"Added status messages" and so on, or "" if no message list changed."""
    old, new = message_lists(before), message_lists(after)
    changes = {}   # kind -> how many texts were gained or lost
    for name in old.keys() | new.keys():
        if old.get(name, ("", 0))[0] != new.get(name, ("", 0))[0]:
            kind = KINDS.get(name, "bot messages")
            changes[kind] = changes.get(kind, 0) + new.get(name, ("", 0))[1] - old.get(name, ("", 0))[1]
    if len(changes) > 2:
        return "Updated several kinds of messages"
    parts = [("Added " if n > 0 else "Removed " if n < 0 else "Edited ") + kind for kind, n in sorted(changes.items())]
    return " and ".join([parts[0]] + [p[0].lower() + p[1:] for p in parts[1:]]) if parts else ""


def pick_note(before: str, after: str) -> str:
    written = re.findall(r"^Status:[ \t]*(.+)$", git("log", "--format=%B", f"{before}..{after}"), re.M | re.I)
    if written:
        return written[0].strip()   # newest commit first
    from_messages = message_note(before, after)
    if from_messages:
        return from_messages
    title = git("log", "-1", "--no-merges", "--format=%s", f"{before}..{after}").strip()
    # Quoted text may be a message's wording, hidden commands should stay hidden, and GitHub's own
    # "Update main.py" titles say nothing useful.
    if (not title or re.search(r"[\"\u201c\u201d]|(?<!\w)['\u2018]|hidden|secret", title, re.I)
            or re.fullmatch(r"(Update|Create|Delete|Rename) \S+\.\w+.*", title)):
        return PLAIN_NOTE
    return title


def shorten(text: str) -> str:
    if len(text) <= MAX_LENGTH:
        return text
    return text[:MAX_LENGTH].rsplit(" ", 1)[0].rstrip(" ,;:-") + "\u2026"


if __name__ == "__main__":
    after = git("rev-parse", "HEAD").strip()
    before = os.environ.get("BEFORE", "")   # the newest commit before this push
    if not before.strip("0") or subprocess.run(["git", "merge-base", "--is-ancestor", before, after], capture_output=True).returncode:
        before = after + "~1"
    try:
        note = shorten(pick_note(before, after))
    except Exception as e:
        print(f"Couldn't work out the update note: {e}")
        note = PLAIN_NOTE
    with open("src/update_note.txt", "w", encoding="utf-8") as f:
        f.write(f"{int(time.time())}\n{note}\n")   # when it was deployed, then the text
    print(f"Update note: {note}")
