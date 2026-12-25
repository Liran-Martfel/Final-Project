"""Telegram bot: the same restaurant chatbot as in Gradio, in a Telegram chat.

Run:
    py my_restaurant_telegram.py

The .env file must contain TELEGRAM_BOT_TOKEN=... (the token from BotFather).

To start automatically with the computer, put a shortcut in the Windows Startup
folder that runs this file with pyw (no window). The output then goes to
telegram_bot.log in this folder, and the bot restarts by itself whenever one of
its code files changes.

The bot asks Telegram for new messages in a loop (long polling), so it works on a
home computer without a public address. A booking made here is saved with the
chat ID, and n8n sends the confirmation, update, cancellation and reminder to
that chat.
"""
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

from dotenv import load_dotenv

from my_restaurant_chatbot import RestaurantChatbot, reminder_loop
from my_restaurant_db import initialize_database

FOLDER = Path(__file__).parent
DB_PATH = str(FOLDER / "my_restaurant.sqlite")
API = "https://api.telegram.org/bot{token}/{method}"
MAX_MESSAGE = 4096  # The longest message Telegram accepts.
WAIT_SECONDS = 30   # How long Telegram waits for a new message before answering "nothing".
LOCK_PORT = 47213   # A local port that makes sure only one copy of the bot runs.
LOG_FILE = FOLDER / "telegram_bot.log"
# A change to any of these files restarts a bot that runs without a window.
CODE_FILES = [FOLDER / name for name in
              ("my_restaurant_chatbot.py", "my_restaurant_db.py", "my_restaurant_telegram.py")]
WELCOME = (
    "שלום! אני הבוט של {restaurant}.\n"
    "אפשר להזמין שולחן, לעדכן או לבטל הזמנה, לראות את ההזמנות שלך, "
    "ולשאול על התפריט ועל שעות הפתיחה.\n"
    "הזמנה שתעשה כאן תשלח לך גם אישור ותזכורת בשיחה הזו."
)

# One chatbot per Telegram chat, so requests of different people never mix.
bots = {}


def call(token: str, method: str, **params):
    """Call a Telegram Bot API method.

    Args:
        token: The bot token.
        method: The API method, e.g. "sendMessage".
        **params: The method's parameters.

    Returns:
        The "result" field of Telegram's answer.
    """
    request = urllib.request.Request(
        API.format(token=token, method=method),
        data=json.dumps(params).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=WAIT_SECONDS + 10) as response:
        return json.load(response)["result"]


def send(token: str, chat_id, text: str):
    """Send a message, split into parts if it is too long for Telegram."""
    for start in range(0, len(text), MAX_MESSAGE):
        call(token, "sendMessage", chat_id=chat_id, text=text[start:start + MAX_MESSAGE])


def reply_to(chat_id: str, text: str) -> str:
    """Return the chatbot's reply to one message from one chat.

    Args:
        chat_id: The Telegram chat.
        text: The message.

    Returns:
        The reply to send. "/start" begins a new conversation with a welcome message.
    """
    if text.strip() == "/start":
        bots.pop(chat_id, None)  # A new conversation starts from scratch.
        bot = bots[chat_id] = RestaurantChatbot(DB_PATH, telegram_chat_id=chat_id)
        return WELCOME.format(restaurant=bot.restaurant_name)
    if chat_id not in bots:
        bots[chat_id] = RestaurantChatbot(DB_PATH, telegram_chat_id=chat_id)
    try:
        return bots[chat_id].answer(text)
    except Exception as error:
        print("שגיאה:", error)
        return "משהו השתבש. נסה שוב בעוד רגע."


def code_version() -> list:
    """Return the modification times of the code files, to notice when they change."""
    return [path.stat().st_mtime if path.exists() else 0 for path in CODE_FILES]


def restart(token: str, offset: int, lock):
    """Start a fresh copy of the bot with the new code, and stop this one.

    Args:
        token: The bot token.
        offset: The next update ID. Telegram is told that everything before it was
            handled, so the new copy does not answer the same messages again.
        lock: This copy's single-instance lock. It is released first, so the new copy can take it.
    """
    print(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} הקוד השתנה, הבוט עולה מחדש")
    try:
        call(token, "getUpdates", offset=offset, timeout=0)
    except Exception as error:
        print(f"אישור ההודעות לפני ההפעלה מחדש נכשל ({type(error).__name__})")
    lock.close()
    subprocess.Popen([sys.executable, str(Path(__file__).resolve())], cwd=FOLDER)
    os._exit(0)  # Ends the reminder thread too.


def run(token: str, lock=None, windowless: bool = False):
    """Wait for messages and answer each one, until the program is stopped.

    Args:
        token: The bot token.
        lock: The single-instance lock, released before a restart.
        windowless: True under pyw: restart by itself when the code changes.
            In a terminal window it only prints a notice.
    """
    offset = 0
    started_with = code_version()
    notified = False
    print("בוט הטלגרם פועל. כדי לעצור: Ctrl+C")
    while True:
        if code_version() != started_with:
            if windowless:
                restart(token, offset, lock)
            elif not notified:
                print("הקוד השתנה. כדי להפעיל את הגרסה החדשה: Ctrl+C והרצה מחדש")
                notified = True
        try:
            updates = call(token, "getUpdates", offset=offset, timeout=WAIT_SECONDS,
                           allowed_updates=["message"])
        except Exception as error:
            # Print only the error type: the URL contains the token.
            print(f"אין חיבור לטלגרם ({type(error).__name__}), מנסה שוב בעוד 5 שניות")
            time.sleep(5)
            continue
        for update in updates:
            offset = update["update_id"] + 1  # So Telegram does not send this message again.
            message = update.get("message") or {}
            if not message.get("text"):
                continue  # Photos, stickers and so on.
            chat_id = str(message["chat"]["id"])
            try:
                send(token, chat_id, reply_to(chat_id, message["text"]))
            except Exception as error:
                print(f"שליחת תשובה נכשלה ({type(error).__name__})")


def only_one_bot():
    """Take the single-instance lock.

    Two copies of the bot would both ask Telegram for the same messages,
    and Telegram refuses that.

    Returns:
        The lock (keep a reference to it while the bot runs), or None if another
        copy of the bot is already running.
    """
    for attempt in range(5):
        lock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            lock.bind(("127.0.0.1", LOCK_PORT))
            return lock
        except OSError:
            lock.close()
            # Right after a restart the old copy may still be closing: wait a moment.
            if attempt < 4:
                time.sleep(1)
    return None


def log_to_file_without_a_window() -> bool:
    """Under pyw there is no window and print() goes nowhere, so write to LOG_FILE instead.

    Returns:
        True when running without a window.
    """
    if sys.stdout is not None:
        return False
    log = open(LOG_FILE, "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = log
    print(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} הבוט עלה")
    return True


if __name__ == "__main__":
    no_window = log_to_file_without_a_window()
    running_lock = only_one_bot()
    if running_lock is None:
        raise SystemExit("בוט הטלגרם כבר רץ (אולי הוא עלה אוטומטית עם המחשב).")
    load_dotenv(FOLDER / ".env")
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not bot_token:
        raise SystemExit("לא נמצא טוקן. בקובץ .env צריכה להיות שורה שמתחילה ב: TELEGRAM_BOT_TOKEN=")
    initialize_database(DB_PATH)
    threading.Thread(target=reminder_loop, args=(DB_PATH,), daemon=True).start()  # Reminders.
    run(bot_token, running_lock, windowless=no_window)
