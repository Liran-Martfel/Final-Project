"""Automated tests for the restaurant chatbot. Run: py -m unittest test_restaurant

The tests never call Gemini and never touch the real bookings: the model's
answers are written in advance, and the data is kept in a temporary file.
"""
import json
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta

from langchain_core.language_models.fake_chat_models import FakeListChatModel

import my_restaurant_db as db
from my_restaurant_chatbot import RestaurantChatbot, normalize_phone, send_reminders


def next_day(weekday: int) -> str:
    """A date at least a month ahead that falls on this weekday (Monday = 0)."""
    day = date.today() + timedelta(days=30)
    while day.weekday() != weekday:
        day += timedelta(days=1)
    return day.isoformat()


SUNDAY, FRIDAY = next_day(6), next_day(4)
PHONE = "0500000001"


class RestaurantTest(unittest.TestCase):

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.folder.cleanup)
        self.path = os.path.join(self.folder.name, "test.sqlite")
        db.initialize_database(self.path)
        self.bot = RestaurantChatbot(self.path)
        self.sent = []
        self.bot._notify_n8n = lambda data, event: self.sent.append((event, data["id"]))

    def say(self, message, category=None, then=None, **details):
        """Send a message to the chatbot.

        Args:
            message: The user's message.
            category: What the fake model "classified" it as. None skips the model.
            then: The fake model's second answer. Defaults to `details` as JSON.
            **details: The booking details the fake model "extracted".
        """
        replies = [category, then or json.dumps(details)] if category else ["unused"]
        self.bot.llm = FakeListChatModel(responses=replies)
        return self.bot.answer(message)

    def start_booking(self, **changes):
        """Give all the booking details and answer the extra questions, up to the confirmation."""
        details = dict(customer_name="לירן", phone=PHONE,
                       date=SUNDAY, time="19:00", party_size=2, area="outside")
        details.update(changes)
        reply = self.say("תזמין", "reservation", **details)
        if "בקשה מיוחדת" in reply:
            reply = self.say("אין")
        if "לאיזה מייל" in reply:
            reply = self.say("אין")
        return reply

    def book(self, **changes):
        """Make a booking and confirm it."""
        self.start_booking(**changes)
        return self.say("כן")

    def active(self):
        """Return the confirmed bookings in the test database."""
        return db.get_reservations(self.path)

    # ---------- Booking ----------

    def test_nothing_is_saved_before_confirmation(self):
        self.assertIn("לאשר את ההזמנה", self.start_booking())
        self.assertEqual(self.active(), [])
        self.assertIn("נשמרה", self.say("כן"))
        self.assertEqual(self.active()[0]["area"], "outside")
        self.assertEqual(self.sent, [("reservation", 1)])

    def test_special_request_is_a_separate_question(self):
        reply = self.say("תזמין", "reservation", customer_name="לירן", phone=PHONE,
                         date=SUNDAY, time="19:00", party_size=2, area="outside")
        self.assertIn("בקשה מיוחדת", reply)
        self.assertNotIn("לאשר", reply)
        self.assertIn("לאיזה מייל", self.say("ללא"))
        self.assertIn("לאשר", self.say("אין"))
        self.assertIn("נשמרה", self.say("כן"))

    def test_email_is_asked_and_saved(self):
        sent = []
        self.bot._notify_n8n = lambda data, event: sent.append(data)
        reply = self.say("תזמין", "reservation", customer_name="לירן",
                         phone=PHONE, date=SUNDAY, time="19:00", party_size=2,
                         area="outside", notes="יום הולדת")
        self.assertIn("לאיזה מייל", reply)
        reply = self.say("liran@example.com", "reservation")
        self.assertIn("liran@example.com", reply)
        self.say("כן")
        self.assertEqual(self.active()[0]["email"], "liran@example.com")
        self.assertEqual(sent[0]["email"], "liran@example.com")

    def test_email_can_be_skipped(self):
        self.say("תזמין", "reservation", customer_name="לירן",
                 phone=PHONE, date=SUNDAY, time="19:00", party_size=2,
                 area="outside", notes="יום הולדת")
        self.assertIn("לאשר את ההזמנה", self.say("אין"))
        self.say("כן")
        self.assertIsNone(self.active()[0]["email"])

    def test_bad_email_is_refused(self):
        self.say("תזמין", "reservation", customer_name="לירן",
                 phone=PHONE, date=SUNDAY, time="19:00", party_size=2,
                 area="outside", notes="יום הולדת")
        self.assertIn("לא נראית תקינה", self.say("liran@", "reservation", email="liran@"))

    def test_special_request_is_saved(self):
        self.say("תזמין", "reservation", customer_name="לירן", phone=PHONE,
                 date=SUNDAY, time="19:00", party_size=2, area="outside")
        self.assertIn("לאיזה מייל", self.say("יום הולדת", "reservation", notes="יום הולדת"))
        self.assertIn("לאשר", self.say("אין"))
        self.say("כן")
        self.assertEqual(self.active()[0]["notes"], "יום הולדת")

    def test_no_means_nothing_happens(self):
        self.start_booking()
        self.assertIn("לא ביצעתי", self.say("לא"))
        self.assertEqual(self.active(), [])

    def test_missing_details_are_collected_over_several_messages(self):
        reply = self.say("תזמין על שם לירן", "reservation",
                         customer_name="לירן", date=SUNDAY)
        self.assertIn("שעה", reply)
        self.assertNotIn("תאריך", reply)
        reply = self.say("19:00, שניים, 050...", "general", time="19:00", party_size=2, phone=PHONE)
        self.assertIn("איפה תרצה לשבת", reply)
        self.assertIn("בקשה מיוחדת", self.say("בבר", "reservation", area="בבר"))
        self.assertIn("לאיזה מייל", self.say("אין"))
        self.assertIn("לאשר את ההזמנה", self.say("אין"))
        self.say("כן")
        self.assertEqual(self.active()[0]["area"], "bar")

    def test_details_can_be_corrected_before_confirmation(self):
        self.start_booking()
        reply = self.say("בעצם 4, ויש אלרגיה", "update", party_size=4, notes="אלרגיה לאגוזים")
        self.assertIn("סועדים: 4", reply)
        self.say("כן")
        self.assertEqual(self.active()[0]["notes"], "אלרגיה לאגוזים")

    def test_question_in_the_middle_does_not_lose_the_booking(self):
        self.start_booking()
        reply = self.say("מה השעות?", "hours", then="פתוח עד 22:00")
        self.assertIn("נחזור לבקשה שלך", reply)
        self.assertIn("נשמרה", self.say("כן"))

    def test_date_without_a_year_is_the_coming_one(self):
        from datetime import date as day
        today = day.today()
        wrong = today.replace(year=today.year - 1) - timedelta(days=1)  # The model's wrong year.
        fixed = RestaurantChatbot._next_year_if_needed(wrong, f"ב-{wrong:%d.%m}")
        self.assertGreaterEqual(fixed, today)
        self.assertEqual((fixed.month, fixed.day), (wrong.month, wrong.day))

    def test_date_with_a_past_year_is_still_refused(self):
        self.assertIn("כבר עבר", self.start_booking(date="2020-01-01"))

    def test_past_date_and_large_group_are_refused(self):
        self.assertIn("כבר עבר", self.start_booking(date="2020-01-01"))
        self.bot._reset()
        self.assertIn("להתקשר", self.start_booking(party_size=13))

    def test_same_day_and_time_is_not_booked_twice(self):
        self.book()
        reply = self.start_booking()
        self.assertIn("כבר יש לך הזמנה ביום ובשעה האלה", reply)
        self.assertIsNone(self.bot.action)
        self.assertEqual(len(self.active()), 1)

    def test_confirmation_shows_one_detail_per_line(self):
        reply = self.start_booking(notes="יום הולדת")
        self.assertIn("\nשעה: 19:00\n", reply)
        self.assertIn("\nבקשה מיוחדת: יום הולדת\n", reply)

    def test_update_confirmation_lists_the_changes(self):
        self.book()
        reply = self.say("תעביר ל-20:00", "update", time="20:00")
        self.assertIn("במקום בשעה 19:00, ההזמנה עכשיו בשעה 20:00", reply)

    def test_second_booking_on_the_same_day_gets_a_warning(self):
        self.book()
        self.assertIn("כבר יש לך הזמנה", self.start_booking(time="20:00"))

    # ---------- Opening hours ----------

    def test_closed_hours(self):
        self.assertIn("17:00-22:00", self.start_booking(time="22:30"))
        self.bot._reset()
        self.assertIn("17:00-22:00", self.start_booking(time="12:00"))

    def test_last_booking_is_an_hour_before_closing(self):
        self.assertIn("דקות לפני הסגירה", self.start_booking(time="21:30"))
        self.bot._reset()
        self.assertIn("לאשר", self.start_booking(time="21:00"))

    def test_open_after_midnight(self):
        self.assertIn("לאשר", self.start_booking(date=FRIDAY, time="23:30"))
        self.bot._reset()
        self.assertIn("18:00-02:00", self.start_booking(date=FRIDAY, time="01:30"))

    def test_closed_day_in_the_database(self):
        import sqlite3
        with sqlite3.connect(self.path) as conn:
            conn.execute("UPDATE opening_hours SET open_time = 'סגור', close_time = 'סגור'"
                         " WHERE day_of_week = 'ראשון'")
        self.assertIn("סגורה", self.start_booking())

    def test_restaurant_name_comes_from_the_database(self):
        sent = []
        self.bot._notify_n8n = lambda data, event: sent.append(data)
        self.assertIn(f"ב-{db.DETAILS_ROW[0]}", self.start_booking())
        self.say("כן")
        self.assertEqual(self.active()[0]["restaurant"], db.DETAILS_ROW[0])
        self.assertEqual(sent[0]["restaurant"], db.DETAILS_ROW[0])

    def test_restaurant_name_is_never_asked(self):
        reply = self.say("תזמין", "reservation", customer_name="לירן", phone=PHONE,
                         date=SUNDAY, time="19:00", party_size=2)
        self.assertNotIn("מסעדה", reply)

    # ---------- Goodbye ----------

    def test_goodbye(self):
        self.assertIn("נתראה", self.say("זהו לבנתיים, תודה"))
        self.assertIn("נתראה", self.say("ביי"))
        self.assertIn("נתראה", self.say("סיימתי להיום", "goodbye"))

    def test_goodbye_in_the_middle_saves_nothing(self):
        self.start_booking()
        self.assertIn("לא בוצעה", self.say("תודה, להתראות"))
        self.assertEqual(self.active(), [])
        self.assertIsNone(self.bot.action)

    def test_thanks_with_a_request_is_not_goodbye(self):
        self.assertFalse(RestaurantChatbot._is_goodbye("תודה, אני רוצה להזמין שולחן"))

    # ---------- Free seats ----------

    def test_full_area_offers_the_other_areas(self):
        db.book_reservation(self.path, "קבוצה", SUNDAY, "19:00", 9, "0500000002", "bar")
        reply = self.start_booking(area="bar")
        self.assertIn("בבר אין מספיק מקום", reply)
        self.assertIn("בפנים (40 מקומות)", reply)

    def test_full_restaurant_offers_other_times(self):
        for area, (_, seats) in db.AREAS.items():
            db.book_reservation(self.path, "קבוצה", SUNDAY, "19:00", seats, "0500000002", area)
        self.assertIn("18:30", self.start_booking())

    def test_seat_taken_while_waiting_for_confirmation(self):
        self.start_booking()
        db.book_reservation(self.path, "אחר", SUNDAY, "19:00", 20, "0500000002", "outside")
        self.assertIn("אין מספיק מקום", self.say("כן"))
        self.assertEqual(len(self.active()), 1)

    # ---------- Update, show and cancel ----------

    def test_update_changes_only_what_was_asked(self):
        self.book()
        self.assertIn("לעדכן את הזמנה", self.say("תעביר פנימה, 5", "update", party_size=5, area="inside"))
        self.say("כן")
        booking = self.active()[0]
        self.assertEqual((booking["party_size"], booking["area"], booking["time"]),
                         (5, "inside", "19:00"))

    def test_update_ignores_the_seats_of_the_same_booking(self):
        self.book(party_size=8, area="bar")
        self.assertIn("לעדכן את הזמנה", self.say("ל-9", "update", party_size=9))

    def test_a_stranger_cannot_reach_the_booking(self):
        self.book()
        self.bot = RestaurantChatbot(self.path)
        self.assertIn("טלפון", self.say("תבטל את הזמנה 1", "cancellation", reservation_id=1))
        reply = self.say("0500000009", "cancellation", phone="0500000009")
        self.assertIn("לא מצאתי", reply)
        self.assertEqual(len(self.active()), 1)

    def test_cancel_after_confirmation(self):
        self.book()
        self.assertIn("לבטל?", self.say("תבטל", "cancellation"))
        self.assertEqual(len(self.active()), 1)
        self.assertIn("בוטלה", self.say("כן"))
        self.assertEqual(self.active(), [])
        self.assertEqual(self.sent[-1], ("cancellation", 1))

    def test_several_bookings_ask_which_one(self):
        self.book()
        self.book(time="20:00")
        self.assertIn("מה מספר ההזמנה", self.say("תבטל", "cancellation"))
        self.assertIn("הזמנה 2", self.say("2", "general", reservation_id=2))
        self.say("כן")
        self.assertEqual([b["id"] for b in self.active()], [1])

    def test_my_bookings_during_a_booking_keeps_it(self):
        self.book(time="20:00", party_size=6)
        reply = self.start_booking(time="19:30")
        self.assertIn("כבר יש לך הזמנה באותו יום בשעה 20:00 (הזמנה 1)", reply)
        reply = self.say("איזו הזמנה יש לי כבר?", "my_bookings")
        self.assertIn("הזמנה 1", reply)
        self.assertIn("נחזור לבקשה שלך: לאשר את ההזמנה", reply)
        self.assertIn("נשמרה", self.say("כן"))
        self.assertEqual(len(self.active()), 2)

    def test_phone_is_remembered_after_a_new_request(self):
        self.start_booking()
        self.say("לא")
        reply = self.say("מה ההזמנות שלי?", "my_bookings")
        self.assertNotIn("מה מספר הטלפון", reply)

    def test_my_bookings(self):
        self.book()
        self.assertIn("הזמנה 1", self.say("מה ההזמנות שלי?", "my_bookings"))

    # ---------- Notifying n8n ----------

    def capture_request(self, secret=None):
        """Send one event to a fake n8n and return the request that went out."""
        import urllib.request
        from unittest import mock
        sent = []
        env = {"N8N_WEBHOOK_URL": "http://localhost:5678/webhook/restaurant"}
        if secret:
            env["N8N_WEBHOOK_SECRET"] = secret
        bot = RestaurantChatbot(self.path)
        with mock.patch.dict(os.environ, env), \
             mock.patch.object(urllib.request, "urlopen", lambda req, timeout: sent.append(req) or mock.MagicMock()):
            os.environ.pop("N8N_WEBHOOK_SECRET", None) if not secret else None
            bot._notify_n8n({"id": 1}, "reservation")
        return sent[0]

    def test_update_is_sent_to_n8n(self):
        events = []
        self.bot._notify_n8n = lambda data, event: events.append((event, data))
        self.book()
        self.say("תעביר לשעה 20:00", "update", time="20:00")
        self.say("כן")
        event, data = events[-1]
        self.assertEqual(event, "update")
        self.assertEqual(data["time"], "20:00")
        self.assertEqual(data["changed"], ["time"])
        self.assertEqual(data["changes_text"], "במקום בשעה 19:00, ההזמנה עכשיו בשעה 20:00")
        self.assertEqual(data["original_date"], SUNDAY)

    def test_changes_text_lists_every_change(self):
        old = {"date": "2026-12-30", "time": "20:00", "party_size": 4,
               "area": "inside", "notes": None}
        text = RestaurantChatbot._changes_text(
            old, {"date": "2026-12-31", "time": "19:00", "party_size": 6,
                  "area": "bar", "notes": "יום הולדת"})
        self.assertEqual(text.splitlines(), [
            "במקום בתאריך 30.12.2026, ההזמנה עכשיו בתאריך 31.12.2026",
            "במקום בשעה 20:00, ההזמנה עכשיו בשעה 19:00",
            "כמות המוזמנים השתנתה מ-4 ל-6",
            "מקום הישיבה השתנה: במקום בפנים, עכשיו בבר",
            "נוספה בקשה מיוחדת: יום הולדת",
        ])

    def test_n8n_gets_the_secret_header(self):
        request = self.capture_request(secret="s3cret")
        self.assertEqual(request.get_header("X-webhook-secret"), "s3cret")
        self.assertEqual(json.loads(request.data)["event"], "reservation")

    def test_n8n_gets_the_area_in_hebrew(self):
        import urllib.request
        from unittest import mock
        sent = []
        bot = RestaurantChatbot(self.path)
        with mock.patch.dict(os.environ, {"N8N_WEBHOOK_URL": "http://localhost:5678/webhook/restaurant"}), \
             mock.patch.object(urllib.request, "urlopen", lambda req, timeout: sent.append(req) or mock.MagicMock()):
            bot._notify_n8n({"id": 1, "area": "bar"}, "reservation")
        self.assertEqual(json.loads(sent[0].data)["area_name"], "בבר")

    def test_n8n_without_a_secret_sends_no_header(self):
        request = self.capture_request()
        self.assertIsNone(request.get_header("X-webhook-secret"))

    # ---------- Telegram ----------

    def test_telegram_booking_saves_the_chat(self):
        events = []
        self.bot = RestaurantChatbot(self.path, telegram_chat_id="12345")
        self.bot._notify_n8n = lambda data, event: events.append((event, data))
        self.book()
        self.assertEqual(self.active()[0]["telegram_chat_id"], "12345")
        self.assertEqual(events[-1][1]["telegram_chat_id"], "12345")

    def test_gradio_booking_has_no_chat(self):
        self.book()
        self.assertIsNone(self.active()[0]["telegram_chat_id"])

    def test_update_from_telegram_connects_the_chat(self):
        self.book()  # A booking from Gradio, without Telegram.
        events = []
        self.bot = RestaurantChatbot(self.path, telegram_chat_id="777")
        self.bot._notify_n8n = lambda data, event: events.append((event, data))
        self.say("תעביר לשעה 20:00", "update", phone=PHONE, time="20:00")
        self.say("כן")
        self.assertEqual(events[-1][1]["telegram_chat_id"], "777")
        self.assertEqual(self.active()[0]["telegram_chat_id"], "777")

    def test_telegram_chats_do_not_mix(self):
        import my_restaurant_telegram as telegram
        from unittest import mock
        telegram.bots.clear()
        with mock.patch.object(telegram, "DB_PATH", self.path), \
             mock.patch.object(RestaurantChatbot, "answer", lambda bot, text: "תשובה"):
            self.assertIn("שלום", telegram.reply_to("1", "/start"))
            telegram.reply_to("1", "שלום")
            telegram.reply_to("2", "שלום")
        self.assertEqual(set(telegram.bots), {"1", "2"})
        self.assertEqual(telegram.bots["1"].telegram_chat_id, "1")
        self.assertIsNot(telegram.bots["1"], telegram.bots["2"])
        telegram.bots.clear()

    def test_only_one_telegram_bot_runs(self):
        import my_restaurant_telegram as telegram
        first = telegram.only_one_bot()
        self.addCleanup(lambda: first and first.close())
        if first is None:
            self.skipTest("the real bot is running on this computer")
        from unittest import mock
        with mock.patch.object(telegram.time, "sleep", lambda seconds: None):
            self.assertIsNone(telegram.only_one_bot())

    def test_restart_confirms_the_handled_messages(self):
        import my_restaurant_telegram as telegram
        from unittest import mock
        calls = []
        lock = mock.MagicMock()
        with mock.patch.object(telegram, "call", lambda token, method, **p: calls.append((method, p))), \
             mock.patch.object(telegram.subprocess, "Popen"), \
             mock.patch.object(telegram.os, "_exit"):
            telegram.restart("token", 42, lock)
        self.assertEqual(calls, [("getUpdates", {"offset": 42, "timeout": 0})])
        lock.close.assert_called_once()

    def test_long_telegram_message_is_split(self):
        import my_restaurant_telegram as telegram
        from unittest import mock
        parts = []
        with mock.patch.object(telegram, "call", lambda token, method, **p: parts.append(p["text"])):
            telegram.send("token", 1, "א" * 5000)
        self.assertEqual([len(p) for p in parts], [4096, 904])

    # ---------- Reminders ----------

    def book_in(self, hours):
        """Save a booking that starts in this many hours from now."""
        start = datetime.now() + timedelta(hours=hours)
        return db.book_reservation(self.path, "לירן", start.strftime("%Y-%m-%d"),
                                   start.strftime("%H:%M"), 2, PHONE)

    def due(self, minutes_from_now=0):
        later = datetime.now() + timedelta(minutes=minutes_from_now)
        return [b["id"] for b in db.get_reminders(self.path, now=later)]

    def test_reminder_three_hours_before(self):
        number = self.book_in(5)
        self.assertEqual(self.due(), [])
        self.assertEqual(self.due(minutes_from_now=2 * 60 + 1), [number])

    def test_late_booking_gets_a_reminder_after_15_minutes(self):
        number = self.book_in(2)
        self.assertEqual(self.due(minutes_from_now=14), [])
        self.assertEqual(self.due(minutes_from_now=16), [number])

    def test_reminder_is_sent_once(self):
        number = self.book_in(1)
        sent = []
        sender = type("Sender", (), {"_notify_n8n": lambda self, data, event: sent.append((event, data["id"]))})()
        later = datetime.now() + timedelta(minutes=16)
        for _ in range(2):
            for booking in db.get_reminders(self.path, now=later):
                if db.mark_reminder_sent(self.path, booking["id"]):
                    sender._notify_n8n(booking, "reminder")
        self.assertEqual(sent, [("reminder", number)])

    def test_send_reminders_uses_n8n(self):
        import sqlite3
        number = self.book_in(1)
        send_reminders(self.path, self.bot)
        self.assertEqual(self.sent, [])  # Due only 15 minutes after booking.
        with sqlite3.connect(self.path) as conn:
            conn.execute("UPDATE reservations SET remind_at = '2000-01-01 00:00:00'")
        send_reminders(self.path, self.bot)
        send_reminders(self.path, self.bot)
        self.assertEqual(self.sent, [("reminder", number)])

    def test_two_programs_send_the_reminder_once(self):
        number = self.book_in(1)
        self.assertTrue(db.mark_reminder_sent(self.path, number))
        self.assertFalse(db.mark_reminder_sent(self.path, number))

    def test_changing_the_time_gives_a_new_reminder(self):
        number = self.book_in(1)
        db.mark_reminder_sent(self.path, number)
        self.assertEqual(self.due(minutes_from_now=16), [])
        later = datetime.now() + timedelta(hours=6)
        db.update_reservation(self.path, number, date=later.strftime("%Y-%m-%d"),
                              time=later.strftime("%H:%M"))
        self.assertEqual(self.due(minutes_from_now=16), [])
        self.assertEqual(self.due(minutes_from_now=3 * 60 + 1), [number])

    def test_changing_only_the_party_size_keeps_the_reminder(self):
        number = self.book_in(1)
        db.mark_reminder_sent(self.path, number)
        db.update_reservation(self.path, number, party_size=4)
        self.assertEqual(self.due(minutes_from_now=16), [])

    def test_cancelled_booking_gets_no_reminder(self):
        number = self.book_in(1)
        db.cancel_reservation(self.path, number)
        self.assertEqual(self.due(minutes_from_now=16), [])

    # ---------- Menu and database ----------

    def test_menu_filter(self):
        rows = db.get_menu_items(self.path, vegetarian=True, max_price=50, category="ראשונות")
        self.assertEqual([r["item_name"] for r in rows],
                         ["פטריות מוקפצות", "כרובית צלויה", "חציל בלאדי שרוף"])

    def test_vegetarian_food_leaves_out_drinks(self):
        rows = db.get_menu_items(self.path, vegetarian=True, max_price=50, food_only=True)
        categories = {r["category"] for r in rows}
        self.assertFalse(categories & set(db.DRINK_CATEGORIES))
        self.assertIn("טרמיסו", [r["item_name"] for r in rows])

    def test_vegetarian_question_asks_for_food_only(self):
        self.bot.llm = FakeListChatModel(responses=[json.dumps({"vegetarian": True, "max_price": 50})])
        self.assertTrue(self.bot._menu_filters("מה יש צמחוני עד 50?")["food_only"])

    def test_dairy_desserts_are_vegetarian(self):
        rows = db.get_menu_items(self.path, vegetarian=True, category="קינוחים")
        self.assertIn("טרמיסו", [r["item_name"] for r in rows])

    def test_menu_categories(self):
        categories = db.get_menu_categories(self.path)
        self.assertEqual(categories[0], "ראשונות")
        self.assertIn("בשרים פרימיום", categories)

    def test_menu_question_uses_the_database(self):
        captured = []
        self.bot.llm = FakeListChatModel(responses=[
            "menu", json.dumps({"category": "בשרים פרימיום"}), "יש פילה בקר ב-189"])
        original = self.bot._answer_from_database
        def spy(question, category):
            captured.append(self.bot._menu_filters(question))
            return original(question, category)
        self.bot._menu_filters = lambda question: {"category": "בשרים פרימיום"}
        self.bot._answer_from_database = spy
        self.bot.answer("מה יש בבשרים פרימיום?")
        self.assertEqual(captured, [{"category": "בשרים פרימיום"}])

    def test_menu_answer_is_plain_text(self):
        self.bot.llm = FakeListChatModel(responses=[
            "menu", json.dumps({"category": "קינוחים"}), "## קינוחים\n- **טרמיסו** (48 ₪)"])
        reply = self.bot.answer("אילו קינוחים יש?")
        self.assertEqual(reply, "קינוחים\n- טרמיסו (48 ₪)")

    def test_menu_context_uses_the_shekel_sign(self):
        self.bot.llm = None
        self.assertIn("189 ₪", self.bot.answer("מה יש בתפריט?"))

    def test_menu_without_a_key_shows_the_rows(self):
        self.bot.llm = None
        reply = self.bot.answer("מה יש בתפריט?")
        self.assertIn("פילה בקר", reply)

    def test_restaurant_name_question_without_a_key(self):
        self.bot.llm = None
        self.assertIn(db.DETAILS_ROW[0], self.bot.answer("מה השם של המסעדה?"))

    def test_hours_without_a_key_show_the_details(self):
        self.bot.llm = None
        reply = self.bot.answer("מה שעות הפתיחה?")
        self.assertIn("עד אחרון הלקוחות", reply)
        self.assertIn(db.DETAILS_ROW[1], reply)

    def test_new_restaurant_data_keeps_the_bookings(self):
        import sqlite3
        number = self.book_in(30)
        with sqlite3.connect(self.path) as conn:
            conn.execute("PRAGMA user_version = 2")
            conn.execute("UPDATE menu_items SET price = 1")
        db.initialize_database(self.path)
        self.assertEqual([b["id"] for b in self.active()], [number])
        self.assertNotIn(1, [r["price"] for r in db.get_menu_items(self.path)])

    def test_phone_formats(self):
        self.assertEqual(normalize_phone("+972 50-000 0001"), PHONE)
        self.assertEqual(normalize_phone("050-0000001"), PHONE)
        self.assertIsNone(normalize_phone("123"))


if __name__ == "__main__":
    unittest.main()
