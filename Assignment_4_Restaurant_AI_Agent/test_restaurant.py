"""בדיקות אוטומטיות. להרצה: py -m unittest test_restaurant

הבדיקות לא פונות ל-Gemini ולא נוגעות בהזמנות האמיתיות:
התשובות של המודל כתובות מראש, והנתונים נשמרים בקובץ זמני.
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
        self.bot._search_web = self.fake_hours

    def fake_hours(self, prompt):
        """Instead of searching online: the demo opening hours, by the weekday in the prompt."""
        names = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
        for index, name in enumerate(names):
            if name in prompt:
                _, start, end, _ = db.HOURS_ROWS[index]
                return json.dumps({"found": True, "closed": False, "ranges": [[start, end]]}), []
        return json.dumps({"found": False}), []

    def say(self, message, category=None, then=None, **details):
        """Send a message. category and details are what the model 'understood'."""
        replies = [category, then or json.dumps(details)] if category else ["unused"]
        self.bot.llm = FakeListChatModel(responses=replies)
        return self.bot.answer(message)

    def start_booking(self, **changes):
        details = dict(restaurant="מסעדת בדיקה", customer_name="לירן", phone=PHONE,
                       date=SUNDAY, time="19:00", party_size=2, area="outside")
        details.update(changes)
        reply = self.say("תזמין", "reservation", **details)
        if "בקשה מיוחדת" in reply:
            reply = self.say("אין")
        return reply

    def book(self, **changes):
        self.start_booking(**changes)
        return self.say("כן")

    def active(self):
        return db.get_reservations(self.path)

    # ---------- הזמנה ----------

    def test_nothing_is_saved_before_confirmation(self):
        self.assertIn("לאשר?", self.start_booking())
        self.assertEqual(self.active(), [])
        self.assertIn("נשמרה", self.say("כן"))
        self.assertEqual(self.active()[0]["area"], "outside")
        self.assertEqual(self.sent, [("reservation", 1)])

    def test_special_request_is_a_separate_question(self):
        reply = self.say("תזמין", "reservation", restaurant="מסעדת בדיקה", customer_name="לירן", phone=PHONE,
                         date=SUNDAY, time="19:00", party_size=2, area="outside")
        self.assertIn("בקשה מיוחדת", reply)
        self.assertNotIn("לאשר", reply)
        self.assertIn("לאשר", self.say("ללא"))
        self.assertIn("נשמרה", self.say("כן"))

    def test_special_request_is_saved(self):
        self.say("תזמין", "reservation", restaurant="מסעדת בדיקה", customer_name="לירן", phone=PHONE,
                 date=SUNDAY, time="19:00", party_size=2, area="outside")
        self.assertIn("לאשר", self.say("יום הולדת", "reservation", notes="יום הולדת"))
        self.say("כן")
        self.assertEqual(self.active()[0]["notes"], "יום הולדת")

    def test_no_means_nothing_happens(self):
        self.start_booking()
        self.assertIn("לא ביצעתי", self.say("לא"))
        self.assertEqual(self.active(), [])

    def test_missing_details_are_collected_over_several_messages(self):
        reply = self.say("תזמין על שם לירן", "reservation", restaurant="מסעדת בדיקה",
                         customer_name="לירן", date=SUNDAY)
        self.assertIn("שעה", reply)
        self.assertNotIn("תאריך", reply)
        reply = self.say("19:00, שניים, 050...", "general", time="19:00", party_size=2, phone=PHONE)
        self.assertIn("איפה תרצה לשבת", reply)
        self.assertIn("בקשה מיוחדת", self.say("בבר", "reservation", area="בבר"))
        self.assertIn("לאשר?", self.say("אין"))
        self.say("כן")
        self.assertEqual(self.active()[0]["area"], "bar")

    def test_details_can_be_corrected_before_confirmation(self):
        self.start_booking()
        reply = self.say("בעצם 4, ויש אלרגיה", "update", party_size=4, notes="אלרגיה לאגוזים")
        self.assertIn("4 סועדים", reply)
        self.say("כן")
        self.assertEqual(self.active()[0]["notes"], "אלרגיה לאגוזים")

    def test_question_in_the_middle_does_not_lose_the_booking(self):
        self.start_booking()
        reply = self.say("מה השעות?", "hours", then="פתוח עד 22:00")
        self.assertIn("נחזור לבקשה שלך", reply)
        self.assertIn("נשמרה", self.say("כן"))

    def test_past_date_and_large_group_are_refused(self):
        self.assertIn("כבר עבר", self.start_booking(date="2020-01-01"))
        self.bot._reset()
        self.assertIn("להתקשר", self.start_booking(party_size=13))

    def test_closed_hours(self):
        self.assertIn("22:00", self.start_booking(time="22:30"))
        self.bot._reset()
        self.assertIn("14:30", self.start_booking(date=FRIDAY))

    def test_second_booking_on_the_same_day_gets_a_warning(self):
        self.book()
        self.assertIn("כבר יש לך הזמנה", self.start_booking(time="20:00"))

    # ---------- שעות פתיחה אמיתיות ----------

    def hours_online(self, answer):
        self.bot._search_web = lambda prompt: (json.dumps(answer), [])

    def test_restaurant_is_required(self):
        reply = self.say("תזמין", "reservation", customer_name="לירן", phone=PHONE,
                         date=SUNDAY, time="19:00", party_size=2)
        self.assertIn("באיזו מסעדה", reply)

    def test_closed_on_that_day_online(self):
        self.hours_online({"found": True, "closed": True, "ranges": []})
        self.assertIn("סגורה", self.start_booking())

    def test_outside_the_real_hours(self):
        self.hours_online({"found": True, "closed": False, "ranges": [["12:00", "15:00"], ["18:00", "18:30"]]})
        reply = self.start_booking(time="19:00")
        self.assertIn("12:00-15:00 ו-18:00-18:30", reply)
        self.assertEqual(self.active(), [])

    def test_open_after_midnight(self):
        self.hours_online({"found": True, "closed": False, "ranges": [["18:00", "02:00"]]})
        self.assertIn("לאשר?", self.start_booking(time="23:30"))

    def test_hours_not_found_gives_a_warning(self):
        self.hours_online({"found": False})
        reply = self.start_booking()
        self.assertIn("לאשר?", reply)
        self.assertIn("לא יכולתי לוודא", reply)

    def test_restaurant_is_saved_and_sent_to_n8n(self):
        sent = []
        self.bot._notify_n8n = lambda data, event: sent.append(data)
        self.book(restaurant="מורדן בר")
        self.assertEqual(self.active()[0]["restaurant"], "מורדן בר")
        self.assertEqual(sent[0]["restaurant"], "מורדן בר")

    def test_seats_are_counted_per_restaurant(self):
        db.book_reservation(self.path, "קבוצה", SUNDAY, "19:00", 20, "0500000002", "outside",
                            restaurant="מסעדה אחרת")
        self.assertIn("לאשר?", self.start_booking())

    # ---------- מקום פנוי ----------

    def test_full_area_offers_the_other_areas(self):
        db.book_reservation(self.path, "קבוצה", SUNDAY, "19:00", 9, "0500000002", "bar",
                            restaurant="מסעדת בדיקה")
        reply = self.start_booking(area="bar")
        self.assertIn("בבר אין מספיק מקום", reply)
        self.assertIn("בפנים (40 מקומות)", reply)

    def test_full_restaurant_offers_other_times(self):
        for area, (_, seats) in db.AREAS.items():
            db.book_reservation(self.path, "קבוצה", SUNDAY, "19:00", seats, "0500000002", area,
                                restaurant="מסעדת בדיקה")
        self.assertIn("18:30", self.start_booking())

    def test_seat_taken_while_waiting_for_confirmation(self):
        self.start_booking()
        db.book_reservation(self.path, "אחר", SUNDAY, "19:00", 20, "0500000002", "outside",
                            restaurant="מסעדת בדיקה")
        self.assertIn("אין מספיק מקום", self.say("כן"))
        self.assertEqual(len(self.active()), 1)

    # ---------- עדכון, הצגה וביטול ----------

    def test_update_changes_only_what_was_asked(self):
        self.book()
        self.assertIn("לעדכן?", self.say("תעביר פנימה, 5", "update", party_size=5, area="inside"))
        self.say("כן")
        booking = self.active()[0]
        self.assertEqual((booking["party_size"], booking["area"], booking["time"]),
                         (5, "inside", "19:00"))

    def test_update_ignores_the_seats_of_the_same_booking(self):
        self.book(party_size=8, area="bar")
        self.assertIn("לעדכן?", self.say("ל-9", "update", party_size=9))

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

    def test_my_bookings(self):
        self.book()
        self.assertIn("הזמנה 1", self.say("מה ההזמנות שלי?", "my_bookings"))

    # ---------- תזכורות ----------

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
                sender._notify_n8n(booking, "reminder")
                db.mark_reminder_sent(self.path, booking["id"])
        self.assertEqual(sent, [("reminder", number)])

    def test_send_reminders_uses_n8n(self):
        number = self.book_in(1)
        with self.subTest("not yet"):
            send_reminders(self.path, self.bot)
            self.assertEqual(self.sent, [])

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

    # ---------- תפריט ומסד נתונים ----------

    def ask_menu(self, message, restaurant=None, answer="יש סושי ב-48 ש\"ח"):
        """A menu question. The web search is replaced by a ready answer."""
        self.searched = []
        def fake_search(prompt):
            self.searched.append(prompt)
            return answer, ["wolt.com"]
        self.bot._search_web = fake_search
        return self.say(message, "menu", then=json.dumps({"restaurant": restaurant}))

    def test_menu_is_searched_online(self):
        reply = self.ask_menu("מה יש בתפריט של ג'פניקה מודיעין?", restaurant="ג'פניקה מודיעין")
        self.assertIn("48", reply)
        self.assertIn("wolt.com", reply)
        self.assertIn("ג'פניקה מודיעין", self.searched[0])

    def test_menu_asks_which_restaurant(self):
        self.assertIn("על איזו מסעדה", self.ask_menu("מה יש בתפריט?"))
        self.assertIn("48", self.say("ג'פניקה מודיעין"))
        self.assertIn("ג'פניקה מודיעין", self.searched[0])

    def test_menu_remembers_the_restaurant(self):
        self.ask_menu("מה יש בג'פניקה?", restaurant="ג'פניקה")
        self.ask_menu("ויש משהו צמחוני?")
        self.assertIn("ג'פניקה", self.searched[0])

    def test_menu_question_during_booking_keeps_the_booking(self):
        self.start_booking()
        reply = self.ask_menu("מה יש בתפריט של ג'פניקה?", restaurant="ג'פניקה")
        self.assertIn("נחזור לבקשה שלך", reply)
        self.assertIn("נשמרה", self.say("כן"))

    def test_restaurant_from_the_booking_is_remembered(self):
        self.start_booking(restaurant="מורדן בר")
        self.say("כן")
        self.searched = []
        self.bot._search_web = lambda prompt: (self.searched.append(prompt) or "פתוח עד 01:00", [])
        self.say("ומתי הם פתוחים?", "hours", then=json.dumps({"restaurant": None}))
        self.assertIn("מורדן בר", self.searched[0])

    def test_backup_answer_says_it_is_not_from_the_internet(self):
        self.start_booking()   # באמצע הזמנה, בלי מסעדה לשאלת התפריט
        self.bot.restaurant = None
        reply = self.say("מה יש בתפריט?", "menu", then=json.dumps({"restaurant": None}))
        self.assertTrue(reply.startswith("המידע נלקח ממאגר המידע ולא מהאינטרנט"))

    def test_backup_without_a_key(self):
        self.bot.llm = None
        reply = self.bot.answer("מה יש בתפריט?")
        self.assertTrue(reply.startswith("המידע נלקח ממאגר המידע ולא מהאינטרנט"))
        self.assertIn("חומוס", reply)

    def test_hours_are_searched_online(self):
        self.searched = []
        self.bot._search_web = lambda prompt: (self.searched.append(prompt) or "פתוח עד 23:00", [])
        reply = self.say("מתי ג'פניקה מודיעין פתוחה?", "hours",
                         then=json.dumps({"restaurant": "ג'פניקה מודיעין"}))
        self.assertIn("23:00", reply)
        self.assertIn("opening hours", self.searched[0])

    def test_search_failure_gives_a_clear_message(self):
        def broken(prompt):
            raise RuntimeError("no internet")
        self.bot._search_web = broken
        reply = self.say("מה יש בג'פניקה?", "menu", then=json.dumps({"restaurant": "ג'פניקה"}))
        self.assertIn("לא הצלחתי לחפש", reply)


    def test_menu_filter(self):
        rows = db.get_menu_items(self.path, vegetarian=True, max_price=50, category="ראשונות")
        self.assertEqual([r["item_name"] for r in rows], ["חומוס הבית", "סלט ירוק", "כרובית צלויה"])

    def test_phone_formats(self):
        self.assertEqual(normalize_phone("+972 50-000 0001"), PHONE)
        self.assertEqual(normalize_phone("050-0000001"), PHONE)
        self.assertIsNone(normalize_phone("123"))


if __name__ == "__main__":
    unittest.main()
