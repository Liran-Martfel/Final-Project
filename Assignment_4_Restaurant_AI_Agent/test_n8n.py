"""Send a test event to the local n8n workflow, the same way the chatbot does.

Run from this folder:
    py test_n8n.py                      a test booking
    py test_n8n.py cancellation         a test cancellation
    py test_n8n.py update               a test update
    py test_n8n.py reminder             a test reminder
    py test_n8n.py reservation you@mail.com   a test booking with your email
    py test_n8n.py reminder telegram          a test reminder to your Telegram chat
    py test_n8n.py daily_summary              the owner's daily summary, from the real database
    py test_n8n.py weekly_summary             the owner's weekly summary, from the real database

The summaries go to OWNER_EMAIL from .env, or to an email given after the event.
They cover the current period, the one that the next 22:00 summary will send
(today until 22:00, or this week until Saturday 22:00), so they can be tried at any time.

"telegram" uses the chat of the latest booking made through the Telegram bot,
so make one booking in the bot first.
"""
import json
import os
import sqlite3
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env")
url = os.getenv("N8N_WEBHOOK_URL")
secret = os.getenv("N8N_WEBHOOK_SECRET")
if not url:
    raise SystemExit("N8N_WEBHOOK_URL is missing from .env")

event = sys.argv[1] if len(sys.argv) > 1 else "reservation"
extra = sys.argv[2:]
use_telegram = "telegram" in extra
email = next((arg for arg in extra if "@" in arg), None) or os.getenv("TEST_EMAIL")
chat_id = None
if use_telegram:
    db_file = Path(__file__).parent / "my_restaurant.sqlite"
    with sqlite3.connect(db_file) as conn:
        row = conn.execute("SELECT telegram_chat_id FROM reservations"
                           " WHERE telegram_chat_id IS NOT NULL ORDER BY id DESC LIMIT 1").fetchone()
    if not row:
        raise SystemExit("No booking from the Telegram bot yet. Make one in the bot first.")
    chat_id = row[0]

data = {
    "event": event,
    "id": 999,
    "restaurant": "Eat meat",
    "customer_name": "Test",
    "date": "2026-12-30",
    "time": "20:00",
    "party_size": 2,
    "area": "inside",
    "area_name": "בפנים",
    "contact": "0500000000",
    "notes": None,
    "email": email,
    "telegram_chat_id": chat_id,
}
if event in ("daily_summary", "weekly_summary"):
    from my_restaurant_db import initialize_database
    from my_restaurant_summary import build_summary

    db_file = str(Path(__file__).parent / "my_restaurant.sqlite")
    initialize_database(db_file)
    kind = event.split("_")[0]
    from my_restaurant_chatbot import summary_periods

    # The period that is still running: the one that the next summary will cover.
    future = datetime.now() + (timedelta(days=1) if kind == "daily" else timedelta(days=7))
    start, end = summary_periods(future)[kind]
    summary = build_summary(db_file, kind, start, end, "Eat meat")
    text = summary["text"]
    data = {
        "event": event,
        "restaurant": "Eat meat",
        "owner_email": email or os.getenv("OWNER_EMAIL"),
        "subject": summary["subject"],
        "summary_text": text,
        "summary_html": summary["html"],
        "stats": summary["stats"],
        "period_start": start.strftime("%Y-%m-%d %H:%M"),
        "period_end": end.strftime("%Y-%m-%d %H:%M"),
    }
    if not data["owner_email"]:
        raise SystemExit("Add OWNER_EMAIL=... to .env, or give an email after the event.")
    print(text, "\n")
elif event == "update":
    data.update(time="21:00", party_size=4, changed=["party_size", "time"],
                original_date="2026-12-30",
                changes_text="במקום בשעה 20:00, ההזמנה עכשיו בשעה 21:00\n"
                             "כמות המוזמנים השתנתה מ-2 ל-4")

headers = {"Content-Type": "application/json"}
if secret:
    headers["X-Webhook-Secret"] = secret

request = urllib.request.Request(url, data=json.dumps(data).encode("utf-8"),
                                 headers=headers, method="POST")
try:
    with urllib.request.urlopen(request, timeout=30) as response:
        if event.endswith("_summary"):
            print(f"OK {response.status} - event '{event}' sent to {data['owner_email']}")
        else:
            print(f"OK {response.status} - event '{event}' sent"
                  + (f" with email {email}" if email else " without email")
                  + (" and Telegram" if chat_id else ""))
        print(response.read().decode("utf-8"))
except urllib.error.HTTPError as error:
    print(f"n8n answered {error.code}: {error.read().decode('utf-8', 'replace')}")
    if error.code == 403:
        print("The secret in .env does not match the credential in n8n.")
    if error.code == 404:
        print("The workflow is not published, or the Path is not 'restaurant'.")
except urllib.error.URLError as error:
    print(f"Could not reach n8n: {error.reason}. Is Docker Desktop running?")
