# src/config.py 
import os
import logging

# Set up logging (moved here for global configuration)
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Discord Configuration
DISCORD_TOKEN = os.environ.get('DISCORD_TOKEN') # Ensure this is the correct env var for Discord

# GitHub Configuration
GITHUB_OWNER = "ChadDuffenshmoogle"
GITHUB_REPO = "dictionary-versions"  # ← Changed from "dictionary-bot"  
GITHUB_BRANCH = "main"

YOUR_GITHUB_PAT = os.environ.get('YOUR_GITHUB_PAT') # We'll keep this variable name in this file for clarity and for the bot to be able to use it

# Dictionary File Configuration
BASE_VERSION = "v1.2.4"
FILE_PREFIX = "UNICYCLIST DICTIONARY"
FILE_EXTENSION = ".txt"

# Regex Pattern
ENTRY_PATTERN = r'^(.+?) \((.+?)\) - (.+)$'

# People who can use the bot's admin commands without having Manage Server (Discord user ids).
# This only counts for this bot's commands. It gives them no powers in the server itself.
EXTRA_ADMIN_IDS = {
    391344405484929024,  # Jerry
}

# People who can use !autozoog but no other admin command (Discord user ids).
AUTOZOOG_IDS = {
    549349655104847914,  # Cristian
}

# Streak Nudge Configuration
NUDGE_CHANNEL_ID = 1230001194785701939 #Unicyclist dictionary channel id
NUDGE_STATE_FILE = "nudge_state.json"  # saved in the GitHub repo so it survives restarts
