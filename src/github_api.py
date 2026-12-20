# src/github_api.py

import logging
import requests
import base64
import time
from typing import List, Optional

# Fix the import by using relative import (correct for package structure)
from .config import GITHUB_OWNER, GITHUB_REPO, GITHUB_BRANCH, YOUR_GITHUB_PAT

logger = logging.getLogger(__name__)

def github_says(response) -> str:
    """A short snippet of GitHub's own error reply, added to error messages, e.g. ' GitHub said: 409 "is at abc but expected def"'."""
    try:
        detail = response.json().get("message", "")
    except Exception:
        detail = (response.text or "").strip()
    detail = " ".join(str(detail).split())[:150]
    return f' GitHub said: {response.status_code} "{detail}"' if detail else f" GitHub said: {response.status_code}"


class GitHubAPI:
    """
    A class to interact with the GitHub API for file management.
    """
    def __init__(self):
        if not YOUR_GITHUB_PAT:
            logger.error("GitHub PAT not found in environment variables")
            raise ValueError("GitHub PAT is required")
            
        # file path -> (sha, time read) of the last copy this bot read with get_file_content. A save right
        # after a read uses THAT sha, so if GitHub handed back an old copy (it can lag a few seconds right
        # after a save), the save is refused (409) instead of quietly overwriting the newer file.
        self._read_sha = {}
        self.headers = {
            "Authorization": f"token {YOUR_GITHUB_PAT}",
            "Accept": "application/vnd.github.v3+json"
        }
        self.base_url = f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/contents"
        # Plain-English reason for the last failed read or save, so the bot can tell Discord what went wrong
        self.last_error = ""
        self.last_status = None
        logger.info(f"GitHubAPI initialized for {GITHUB_OWNER}/{GITHUB_REPO}")

    def list_dictionary_files(self) -> List[str]:
        """List all dictionary files in the repository with improved error handling."""
        try:
            # The "git trees" listing has no 1,000-file cap (the "contents" listing does)
            tree_url = f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/git/trees/{GITHUB_BRANCH}"
            logger.info(f"Attempting to list files from: {tree_url}")
            response = requests.get(tree_url, headers=self.headers, timeout=30)
            
            logger.info(f"GitHub API response status: {response.status_code}")
            
            if response.status_code == 401:
                logger.error("GitHub API returned 401 Unauthorized - check your GitHub token")
                return []
            elif response.status_code == 403:
                logger.error("GitHub API returned 403 Forbidden - check your token permissions")
                return []
            elif response.status_code == 404:
                logger.error(f"GitHub API returned 404 Not Found - check if repo {GITHUB_OWNER}/{GITHUB_REPO} exists")
                return []
            
            response.raise_for_status()
            
            files = [f for f in response.json()["tree"] if f["type"] == "blob"]
            logger.info(f"Retrieved {len(files)} total files from GitHub")
            
            # Log all files for debugging
            all_filenames = [file['path'] for file in files]
            logger.info(f"All files in repo: {all_filenames}")
            
            dictionary_files = [
                file['path'] for file in files 
                if file['path'].startswith('UNICYCLIST DICTIONARY') and file['path'].endswith('.txt')
            ]
            
            logger.info(f"Found {len(dictionary_files)} dictionary files: {dictionary_files}")
            
            if not dictionary_files:
                logger.warning("No dictionary files found! This might be why the bot isn't working.")
                logger.warning("Expected files to start with 'UNICYCLIST DICTIONARY' and end with '.txt'")
            
            return dictionary_files
            
        except requests.exceptions.Timeout:
            logger.error("GitHub API request timed out")
            return []
        except requests.exceptions.ConnectionError:
            logger.error("Failed to connect to GitHub API - check your internet connection")
            return []
        except Exception as e:
            logger.error(f"Error listing dictionary files: {e}")
            logger.error(f"Full error details: {type(e).__name__}: {str(e)}")
            return []

    def get_file_content(self, filename: str) -> Optional[str]:
        """Get the content of a file from the repository with improved error handling."""
        try:
            self.last_error = ""
            self.last_status = None
            url = f"{self.base_url}/{filename}"
            logger.info(f"Attempting to get content from: {url}")
            
            response = requests.get(url, headers=self.headers, timeout=30)
            self.last_status = response.status_code
            
            if response.status_code == 404:
                self.last_error = f"`{filename}` wasn't found on GitHub." + github_says(response)
                logger.warning(f"File not found: {filename}")
                # Let's also try to list files again to see what's available
                available_files = self.list_dictionary_files()
                logger.warning(f"Available dictionary files: {available_files}")
                return None
            elif response.status_code == 401:
                self.last_error = "GitHub rejected the bot's token (it may be expired). Reading the file failed." + github_says(response)
                logger.error("GitHub API returned 401 Unauthorized when getting file content")
                return None
            elif response.status_code == 403:
                self.last_error = "GitHub refused access while reading the file (token permissions or rate limit). Try again in a few minutes." + github_says(response)
                logger.error("GitHub API returned 403 Forbidden when getting file content")
                return None
                
            response.raise_for_status()
            file_data = response.json()
            
            # Decode base64 content
            content = base64.b64decode(file_data['content']).decode('utf-8')
            self._read_sha[filename] = (file_data.get('sha'), time.time())
            logger.info(f"Successfully retrieved content for {filename} ({len(content)} characters)")
            return content
            
        except requests.exceptions.Timeout:
            self.last_error = "GitHub took too long to send the file. Try again."
            logger.error(f"Timeout getting file content for {filename}")
            return None
        except requests.exceptions.ConnectionError:
            self.last_error = "The bot couldn't connect to GitHub to read the file. Try again."
            logger.error(f"Connection error getting file content for {filename}")
            return None
        except Exception as e:
            self.last_error = f"Reading the file from GitHub failed ({type(e).__name__}: {str(e)[:150]})."
            logger.error(f"Error getting file content for {filename}: {e}")
            logger.error(f"Full error details: {type(e).__name__}: {str(e)}")
            return None

    def get_file_sha(self, file_path: str) -> Optional[str]:
        """Gets the SHA of a file from the repository."""
        try:
            url = f"{self.base_url}/{file_path}"
            response = requests.get(url, headers=self.headers, timeout=30)
            if response.status_code == 200:
                return response.json()['sha']
            return None
        except Exception as e:
            logger.error(f"Error getting SHA for {file_path}: {e}")
            return None

    def test_connection(self) -> bool:
        """Test the GitHub API connection."""
        try:
            logger.info("Testing GitHub API connection...")
            response = requests.get(self.base_url, headers=self.headers, timeout=10)
            
            if response.status_code == 200:
                logger.info("✅ GitHub API connection successful")
                return True
            else:
                logger.error(f"❌ GitHub API connection failed with status {response.status_code}")
                logger.error(f"Response: {response.text}")
                return False
                
        except Exception as e:
            logger.error(f"❌ GitHub API connection test failed: {e}")
            return False

    # ... rest of your methods remain the same ...
    def create_or_update_file(self, file_path: str, content: str, message: str) -> bool:
        """Creates a new file or updates an existing one."""
        self.last_error = ""
        self.last_status = None
        try:
            # Encode content to base64
            encoded_content = base64.b64encode(content.encode('utf-8')).decode('utf-8')
            
            # Use the sha of the copy that was just read (see _read_sha in __init__); otherwise look it up
            read = self._read_sha.get(file_path)
            sha = read[0] if read and read[0] and time.time() - read[1] < 120 else self.get_file_sha(file_path)
            
            url = f"{self.base_url}/{file_path}"
            payload = {
                "message": message,
                "content": encoded_content,
                "branch": GITHUB_BRANCH
            }
            
            if sha:
                payload["sha"] = sha
                logger.info(f"Updating existing file: {file_path}")
            else:
                logger.info(f"Creating new file: {file_path}")
            
            response = requests.put(url, headers=self.headers, json=payload, timeout=30)
            self.last_status = response.status_code
            
            if response.status_code in [200, 201]:
                logger.info(f"Successfully {'updated' if sha else 'created'} file: {file_path}")
                try:
                    self._read_sha[file_path] = (response.json()["content"]["sha"], time.time())
                except Exception:
                    self._read_sha.pop(file_path, None)
                return True
            else:
                if response.status_code in (409, 422):
                    self._read_sha.pop(file_path, None)
                    self.last_error = f"`{file_path}` changed on GitHub while the bot was saving (another save happened at the same moment, or GitHub was still catching up on the last one). Nothing was saved. Try again in a minute."
                elif response.status_code == 401:
                    self.last_error = "GitHub rejected the bot's token (it may be expired). Nothing was saved."
                elif response.status_code == 403:
                    self.last_error = "GitHub refused the save (token permissions or rate limit). Nothing was saved. Try again in a few minutes."
                elif response.status_code == 404:
                    self.last_error = "GitHub couldn't find the repo or branch to save to. Nothing was saved."
                else:
                    self.last_error = f"GitHub returned error {response.status_code} while saving. Nothing was saved."
                self.last_error += github_says(response)
                logger.error(f"Failed to {'update' if sha else 'create'} file: {file_path}")
                logger.error(f"Status: {response.status_code}, Response: {response.text}")
                return False
                
        except Exception as e:
            self.last_error = f"Saving to GitHub failed ({type(e).__name__}: {str(e)[:150]}). Nothing was saved."
            logger.error(f"Error creating/updating file {file_path}: {e}")
            return False

    def list_commits(self, max_pages: int = 100) -> list:
        """Lists recent commits on the branch, newest first (100 per page)."""
        commits_url = f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/commits"
        all_commits = []
        try:
            for page in range(1, max_pages + 1):
                response = requests.get(
                    commits_url,
                    headers=self.headers,
                    params={"sha": GITHUB_BRANCH, "per_page": 100, "page": page},
                    timeout=30
                )
                response.raise_for_status()
                batch = response.json()
                if not batch:
                    break
                all_commits.extend(batch)
                if len(batch) < 100:
                    break
            logger.info(f"Retrieved {len(all_commits)} commits from GitHub")
            return all_commits
        except Exception as e:
            logger.error(f"Error listing commits: {e}")
            return []

    def get_json_file(self, file_path: str, default: dict) -> dict:
        """Reads a small JSON file from the repo, or returns default if missing."""
        import json
        content = self.get_file_content(file_path)
        if content is None:
            return default
        try:
            return json.loads(content)
        except Exception as e:
            logger.error(f"Could not parse {file_path}: {e}")
            return default
