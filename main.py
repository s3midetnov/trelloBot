import asyncio
import logging
import os
from pathlib import Path
from typing import Optional, Tuple

import requests
from telegram import Update
from telegram.ext import ApplicationBuilder, ContextTypes, MessageHandler, filters


"""
Credential handling:
- Prefer environment variable for Telegram bot token: TELEGRAM_BOT_TOKEN
- Project-relative fallback files under ./.keys/
  - ./.keys/telegrambot
  - ./.keys/trello  (line1: key, line2: token)
- Legacy absolute paths are supported for migration only; if detected, their
  contents are copied into the new project-relative files.
"""

# Constants & paths
TELEGRAM_TOKEN_ENV = "TELEGRAM_BOT_TOKEN"

PROJECT_ROOT = Path(__file__).resolve().parent
KEYS_DIR = PROJECT_ROOT / ".keys"
REL_TELEGRAM_TOKEN_FILE = KEYS_DIR / "telegrambot"
REL_TRELLO_CREDENTIALS_FILE = KEYS_DIR / "trello"

# Legacy absolute paths from the original Kotlin project (used only for migration)
LEGACY_TELEGRAM_TOKEN_FILE = Path(
    "/Users/artem.semidetnov/Documents/Personal/trelloTelegramBot/.keys/telegrambot"
)
LEGACY_TRELLO_CREDENTIALS_FILE = Path(
    "/Users/artem.semidetnov/Documents/Personal/trelloTelegramBot/.keys/trello"
)

TRELLO_API_BASE = "https://api.trello.com/1"
TRELLO_LIST_ID = "64f44b827883df88fe15c65d"  # bucket/list ID from the original code


logging.basicConfig(
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("trello_telegram_bot")


def _read_text_file(path: str) -> Optional[str]:
    p = Path(path)
    try:
        if p.exists():
            return p.read_text(encoding="utf-8").strip()
    except Exception as e:
        logger.error("Failed to read file %s: %s", path, e)
    return None


def _write_text_file(path: Path, content: str) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return True
    except Exception as e:
        logger.error("Failed to write file %s: %s", str(path), e)
        return False


def _migrate_legacy_credentials() -> None:
    """Copy credentials from legacy absolute paths into project-relative .keys/ files.

    This runs opportunistically and never overwrites existing relative files.
    """
    try:
        # Telegram token
        if not REL_TELEGRAM_TOKEN_FILE.exists() and LEGACY_TELEGRAM_TOKEN_FILE.exists():
            legacy = _read_text_file(str(LEGACY_TELEGRAM_TOKEN_FILE))
            if legacy:
                if _write_text_file(REL_TELEGRAM_TOKEN_FILE, legacy + "\n"):
                    logger.info("Migrated Telegram token to %s", REL_TELEGRAM_TOKEN_FILE)

        # Trello credentials
        if not REL_TRELLO_CREDENTIALS_FILE.exists() and LEGACY_TRELLO_CREDENTIALS_FILE.exists():
            legacy_trello = _read_text_file(str(LEGACY_TRELLO_CREDENTIALS_FILE))
            if legacy_trello:
                if _write_text_file(REL_TRELLO_CREDENTIALS_FILE, legacy_trello + ("\n" if not legacy_trello.endswith("\n") else "")):
                    logger.info("Migrated Trello credentials to %s", REL_TRELLO_CREDENTIALS_FILE)
    except Exception as e:
        logger.warning("Credential migration skipped due to error: %s", e)


def get_bot_token() -> Optional[str]:
    token = os.getenv(TELEGRAM_TOKEN_ENV)
    if token:
        return token.strip()
    # Attempt migration once per process start
    _migrate_legacy_credentials()
    return _read_text_file(str(REL_TELEGRAM_TOKEN_FILE))


def get_trello_key_token() -> Optional[Tuple[str, str]]:
    # Attempt migration before reading
    _migrate_legacy_credentials()
    p = REL_TRELLO_CREDENTIALS_FILE
    try:
        if not p.exists():
            logger.error("Trello credentials file not found: %s", str(p))
            return None
        lines = p.read_text(encoding="utf-8").splitlines()
        if len(lines) < 2:
            logger.error("Error: Trello key and token not found in %s", str(p))
            return None
        return lines[0].strip(), lines[1].strip()
    except Exception as e:
        logger.error("Failed to read Trello credentials: %s", e)
        return None


def add_trello_bucket_card(text: str) -> bool:
    creds = get_trello_key_token()
    if not creds:
        return False
    my_key, my_token = creds

    # Split the incoming text into name and description by a double newline, like the Kotlin version
    parts = text.split("\n\n", maxsplit=1)
    name = parts[0]
    desc = parts[1] if len(parts) > 1 else ""

    url = f"{TRELLO_API_BASE}/cards"
    params = {
        "idList": TRELLO_LIST_ID,
        "name": name,
        "desc": desc,
        "key": my_key,
        "token": my_token,
    }

    try:
        # Send as query params with an empty body to mirror the original semantics
        resp = requests.post(url, params=params, data="", headers={"Accept": "application/json"}, timeout=30)
        if not resp.ok:
            logger.error("Unexpected Trello response %s: %s", resp.status_code, resp.text)
            return False
        logger.info("Successfully added Trello card: %s", resp.text)
        return True
    except requests.RequestException as e:
        logger.error("HTTP error talking to Trello: %s", e)
        return False


async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if not message or message.text is None:
        return
    text = message.text
    logger.info("Received message: %s", text)

    # Offload blocking HTTP call to a thread to keep the handler responsive
    success = await asyncio.to_thread(add_trello_bucket_card, text)
    if success:
        await message.reply_text("Card created in Trello ✅")
    else:
        await message.reply_text("Failed to create Trello card ❌ Check server logs.")


def run_bot() -> None:
    token = get_bot_token()
    if not token:
        logger.error(
            "Telegram bot token not provided. Set %s or create file %s",
            TELEGRAM_TOKEN_ENV,
            str(REL_TELEGRAM_TOKEN_FILE),
        )
        return

    application = ApplicationBuilder().token(token).build()
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))

    logger.info("Starting Telegram bot polling...")
    # Use synchronous run_polling to avoid nesting event loops (works in PyCharm/terminal)
    application.run_polling()


def main() -> None:
    try:
        run_bot()
    except (KeyboardInterrupt, SystemExit):
        logger.info("Bot stopped.")


if __name__ == "__main__":
    main()
