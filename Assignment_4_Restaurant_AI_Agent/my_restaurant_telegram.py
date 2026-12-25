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
import http.client
import json
import os
import socket
import subprocess
import sys
import threading
import time
from datetime import timedelta
from pathlib import Path

from dotenv import load_dotenv

from my_restaurant_chatbot import RestaurantChatbot, is_today_command, reminder_loop
from my_restaurant_db import AREAS, get_bookings_between, get_reservation, initialize_database, set_attendance

FOLDER = Path(__file__).parent
DB_PATH = str(FOLDER / "my_restaurant.sqlite")
API_HOST = "api.telegram.org"
MAX_MESSAGE = 4096  # The longest message Telegram accepts.
WAIT_SECONDS = 30   # How long Telegram waits for a new message before answering "nothing".
LOCK_PORT = 47213   # A local port that makes sure only one copy of the bot runs.
LOG_FILE = FOLDER / "telegram_bot.log"
# A change to any of these files restarts a bot that runs without a window.
# .env is watched too, so a new setting takes effect without a manual restart.
CODE_FILES = [FOLDER / name for name in
              ("my_restaurant_chatbot.py", "my_restaurant_db.py", "my_restaurant_summary.py",
               "my_restaurant_telegram.py", ".env")]
WELCOME = (
    "👋 שלום, הגעת ל-{restaurant}!\n"
    "\n"
    "אני יכול לעזור לך:\n"
    "🍽️ להזמין שולחן\n"
    "✏️ לעדכן או לבטל הזמנה\n"
    "📋 לראות את ההזמנות שלך\n"
    "📖 לענות על שאלות על התפריט ושעות הפתיחה\n"
    "\n"
    "אישור ותזכורת על ההזמנה יגיעו לשיחה הזו.\n"
    "במה אפשר לעזור?"
)
# Added to the welcome message in the owner's chat.
OWNER_WELCOME = (
    "\n\n"
    "👑 מצב בעל המסעדה (החלק הזה מופיע רק לך, בעל המסעדה, ולא ללקוחות שמזמינים)\n"
    "\n"
    "כדי לסמן מי הגיע הערב, כתוב:\n"
    "הזמנות היום\n"
    "\n"
    "כל הזמנה תגיע עם כפתורים, ולוחצים על מה שקרה."
)

# One chatbot per Telegram chat, so requests of different people never mix.
bots = {}
# The owner pressed "some came" and the bot waits for a number: chat -> (booking ID, message ID).
waiting_for_guests = {}


def new_bot(chat_id: str) -> RestaurantChatbot:
    """Create the chatbot for one chat. The owner's chat (OWNER_TELEGRAM_CHAT_ID) may mark arrivals."""
    is_owner = bool(chat_id) and chat_id == os.getenv("OWNER_TELEGRAM_CHAT_ID")
    return RestaurantChatbot(DB_PATH, telegram_chat_id=chat_id, is_owner=is_owner)


# One connection to Telegram, kept open and reused. Opening a new one for every call
# (name lookup and encryption handshake each time) made each button press take seconds.
_connection = None


def call(token: str, method: str, **params):
    """Call a Telegram Bot API method, over the shared connection.

    Args:
        token: The bot token.
        method: The API method, e.g. "sendMessage".
        **params: The method's parameters.

    Returns:
        The "result" field of Telegram's answer.
    """
    global _connection
    body = json.dumps(params).encode("utf-8")
    for attempt in range(2):
        if _connection is None:
            _connection = http.client.HTTPSConnection(API_HOST, timeout=WAIT_SECONDS + 10)
        try:
            _connection.request("POST", f"/bot{token}/{method}", body,
                                {"Content-Type": "application/json"})
            response = _connection.getresponse()
            answer = json.loads(response.read())
        except (OSError, http.client.HTTPException):
            # The connection was closed or broken: open a new one and try once more.
            _connection.close()
            _connection = None
            if attempt:
                raise
            continue
        if not answer.get("ok"):
            raise RuntimeError(f"Telegram {method} failed: {answer.get('description')}")
        return answer["result"]


def send(token: str, chat_id, text: str):
    """Send a message, split into parts if it is too long for Telegram."""
    for start in range(0, len(text), MAX_MESSAGE):
        call(token, "sendMessage", chat_id=chat_id, text=text[start:start + MAX_MESSAGE])


# ---------- The owner's attendance buttons ----------

def booking_card(booking: dict) -> tuple:
    """Return the text and the buttons of one booking in the owner's daily list.

    Args:
        booking: A confirmed booking.

    Returns:
        (text, reply_markup): before marking, buttons for every choice; after it,
        one button to change the mark.
    """
    mark = booking.get("attendance")
    line = (f"{booking['time']} · {booking['customer_name']} · "
            f"{booking['party_size']} סועדים · {AREAS[booking['area']][0]}")
    number = booking["id"]
    if mark == "arrived":
        came = booking.get("arrived_guests")
        status = (f"הגיעו {came} מתוך {booking['party_size']}"
                  if came is not None and came != booking["party_size"] else "כולם הגיעו")
        text = f"✅ {line}\n{status}"
    elif mark == "no_show":
        text = f"🚫 {line}\nלא הגיעו"
    else:
        text = f"⏳ {line}"
        return text, {"inline_keyboard": [
            [{"text": "✅ כולם הגיעו", "callback_data": f"att:{number}:arrived"},
             {"text": "🚫 לא הגיעו", "callback_data": f"att:{number}:no_show"}],
            [{"text": "👥 הגיעו חלק", "callback_data": f"att:{number}:partial"}],
        ]}
    return text, {"inline_keyboard": [
        [{"text": "↩️ שינוי", "callback_data": f"att:{number}:clear"}]]}


def send_today_list(token: str, chat_id: str, bot: RestaurantChatbot):
    """Send the owner today's bookings: a title, then one message with buttons per booking."""
    end = bot._current_day_end()
    bookings = [b for b in get_bookings_between(DB_PATH, end - timedelta(days=1), end)
                if b["status"] == "confirmed"]
    if not bookings:
        send(token, chat_id, "אין הזמנות פעילות להיום.")
        return
    guests = sum(b["party_size"] for b in bookings)
    send(token, chat_id, f"📅 הזמנות להיום: {len(bookings)} הזמנות, {guests} סועדים\n"
                         "לחץ מתחת לכל הזמנה על מה שקרה.")
    for booking in bookings:
        text, buttons = booking_card(booking)
        call(token, "sendMessage", chat_id=chat_id, text=text, reply_markup=buttons)


def on_button(token: str, query: dict):
    """Handle a press on one of the owner's attendance buttons.

    Args:
        token: The bot token.
        query: Telegram's callback_query.
    """
    chat_id = str(query.get("message", {}).get("chat", {}).get("id", ""))
    message_id = query.get("message", {}).get("message_id")
    owner = os.getenv("OWNER_TELEGRAM_CHAT_ID")
    if not owner or chat_id != owner or str(query.get("from", {}).get("id")) != owner:
        call(token, "answerCallbackQuery", callback_query_id=query["id"],
             text="רק בעל המסעדה יכול לסמן הגעה.")
        return
    try:
        _, number, choice = query.get("data", "").split(":")
        number = int(number)
    except ValueError:
        call(token, "answerCallbackQuery", callback_query_id=query["id"])
        return
    booking = get_reservation(DB_PATH, number)
    if not booking:
        call(token, "answerCallbackQuery", callback_query_id=query["id"],
             text="ההזמנה הזו כבר לא פעילה.")
        return
    if choice == "partial":
        waiting_for_guests[chat_id] = (number, message_id)
        call(token, "answerCallbackQuery", callback_query_id=query["id"])
        send(token, chat_id, f"כמה הגיעו מההזמנה של {booking['customer_name']} בשעה "
                             f"{booking['time']}? הוזמנו {booking['party_size']}.\nכתוב מספר.")
        return
    waiting_for_guests.pop(chat_id, None)
    attendance = {"arrived": "arrived", "no_show": "no_show", "clear": None}.get(choice, None)
    booking = set_attendance(DB_PATH, number, attendance)
    # Answer the press first, so the button stops spinning at once.
    call(token, "answerCallbackQuery", callback_query_id=query["id"], text="נשמר")
    text, buttons = booking_card(booking)
    call(token, "editMessageText", chat_id=chat_id, message_id=message_id,
         text=text, reply_markup=buttons)


def guests_answer(token: str, chat_id: str, text: str) -> bool:
    """Take the owner's answer to "how many came?". Return True if the message was that answer."""
    if chat_id not in waiting_for_guests:
        return False
    number, message_id = waiting_for_guests.pop(chat_id)
    if not text.strip().isdigit():
        return False  # Something else: answer it as a normal message.
    booking = set_attendance(DB_PATH, number, "arrived", int(text.strip()))
    if not booking:
        send(token, chat_id, "ההזמנה הזו כבר לא פעילה.")
        return True
    card, buttons = booking_card(booking)
    call(token, "editMessageText", chat_id=chat_id, message_id=message_id,
         text=card, reply_markup=buttons)
    send(token, chat_id, f"✔️ נשמר: הגיעו {booking['arrived_guests']} מתוך {booking['party_size']}")
    return True


def handle_message(token: str, chat_id: str, text: str):
    """Answer one text message: the owner's list and number answers, or the chatbot."""
    bot = bots.get(chat_id)
    if bot is None:
        bot = bots[chat_id] = new_bot(chat_id)
    if bot.is_owner and guests_answer(token, chat_id, text):
        return
    if bot.is_owner and not bot.action and is_today_command(text):
        send_today_list(token, chat_id, bot)
        return
    send(token, chat_id, reply_to(chat_id, text))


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
        bot = bots[chat_id] = new_bot(chat_id)
        welcome = WELCOME.format(restaurant=bot.restaurant_name)
        if bot.is_owner:
            welcome += OWNER_WELCOME
        return welcome
    if chat_id not in bots:
        bots[chat_id] = new_bot(chat_id)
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
                           allowed_updates=["message", "callback_query"])
        except Exception as error:
            # Print only the error type: the URL contains the token.
            print(f"אין חיבור לטלגרם ({type(error).__name__}), מנסה שוב בעוד 5 שניות")
            time.sleep(5)
            continue
        for update in updates:
            offset = update["update_id"] + 1  # So Telegram does not send this message again.
            try:
                if "callback_query" in update:
                    on_button(token, update["callback_query"])
                    continue
                message = update.get("message") or {}
                if not message.get("text"):
                    continue  # Photos, stickers and so on.
                handle_message(token, str(message["chat"]["id"]), message["text"])
            except Exception as error:
                print(f"שליחת תשובה נכשלה ({type(error).__name__}: {error})")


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
