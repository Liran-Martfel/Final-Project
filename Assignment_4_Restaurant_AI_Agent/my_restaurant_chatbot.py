"""The restaurant chatbot: answers questions, and books, updates, shows and cancels tables.

The chatbot is the restaurant's own booking channel. The restaurant's name, menu,
opening hours and seats all come from its SQLite database (my_restaurant_db.py).
Gemini is used only to understand free text: to classify each message and to
pull booking details out of it.

The path of every message:
    answer -> classify_question -> _handle_... -> the user confirms -> _execute
"""

import json
import os
import re
import threading
import time
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

from dotenv import load_dotenv
from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import ChatPromptTemplate
from langchain_google_genai import ChatGoogleGenerativeAI

from my_restaurant_summary import SUMMARY_HOUR, build_summary, service_day

from my_restaurant_db import (
    AREAS,
    DAYS,
    book_reservation,
    cancel_reservation,
    claim_summary,
    get_free_seats,
    get_menu_categories,
    get_menu_items,
    get_reminders,
    get_reservations,
    get_reservations_by_phone,
    get_restaurant_details_and_hours,
    initialize_database,
    log_event,
    get_bookings_between,
    get_reservation,
    mark_reminder_sent,
    set_attendance,
    set_telegram_chat,
    update_reservation,
)

# How many times the Gemini library retries a failed call. Its default is 6,
# which can make a single reply take minutes when the quota is used up.
CHAT_RETRIES = 2
# The booking details sent to n8n with every event.
BOOKING_KEYS = ("id", "restaurant", "customer_name", "date", "time", "party_size",
                "contact", "email", "area", "notes", "telegram_chat_id")
EMAIL_PATTERN = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
# The header that carries the secret to n8n. Must match the Header Auth credential in n8n.
WEBHOOK_SECRET_HEADER = "X-Webhook-Secret"
MAX_PARTY_SIZE = 12  # Larger groups are sent to the restaurant's phone.
# The last booking must start at least this long before closing time.
LAST_BOOKING_MINUTES = 60
# Owner summaries: every day at SUMMARY_HOUR, about the 24 hours before it, and on
# WEEKLY_SUMMARY_DAY also about the 7 days before it. A summary missed while the
# computer was off is still sent if it is less than CATCH_UP_HOURS late.
WEEKLY_SUMMARY_DAY = 5  # Saturday (Monday is 0), so the weekly summary comes on Saturday night.
CATCH_UP_HOURS = 12
# Owner commands in Telegram: "הגיע 5", "לא הגיע 5 7", "מחק סימון 5" and "הזמנות היום".
# "בטל סימון" also removes a mark, for owners who write it that way.
CLEAR_MARK_COMMANDS = ("מחק סימון", "בטל סימון")
ATTENDANCE_COMMAND = re.compile(
    r"^\s*(מחק סימון|בטל סימון|לא הגיע|לא הגיעו|הגיע|הגיעו)\s*([\d\s,]*)$")
TODAY_WORDS = {"הזמנות", "ההזמנות", "מגיע", "מגיעים", "רשימת", "רשימה", "מי"}


def is_today_command(text: str) -> bool:
    """Return True for the owner's request for today's list, however it is worded.

    For example "הזמנות היום", "הזמנות להיום", "מי מגיע היום" or "ההזמנות של היום".
    """
    words = re.findall(r"\w+", text)
    has_today = any(word in ("היום", "להיום") for word in words)
    return has_today and len(words) <= 5 and (len(words) == 1 or bool(TODAY_WORDS & set(words)))
ATTENDANCE_NAMES = {"arrived": "הגיעו", "no_show": "לא הגיעו", None: "לא סומן"}
ACTIONS = {"reservation", "update", "cancellation", "my_bookings"}
CATEGORIES = ACTIONS | {"menu", "hours", "general", "goodbye"}

# Short replies that are understood without calling Gemini.
YES = {"כן", "מאשר", "מאשרת", "אישור", "לאשר", "אשר", "כן בבקשה", "בטח",
       "סבבה", "אוקיי", "אוקי", "yes", "ok"}
NO = {"לא", "לא תודה", "no"}
# Answers to "any special request?" that mean "no".
NO_NOTES = {"אין", "ללא", "לא", "לא תודה", "אין צורך", "אין בקשה", "בלי", "no", "none"}
STOP = {"עזוב", "עזבי", "לא משנה", "עצור", "stop"}
# A message made only of these words is a goodbye.
GOODBYE_WORDS = {"זהו", "לבינתיים", "לבנתיים", "תודה", "רבה", "ביי", "להתראות", "נתראה",
                 "יום", "לילה", "טוב", "שבת", "שלום", "סבבה", "אחי", "bye", "thanks"}
GOODBYE = "בסדר גמור, נתראה בפעם הבאה שתרצה לצאת למסעדה (:"


def normalize_phone(value) -> str | None:
    """Normalize an Israeli phone number.

    Args:
        value: A phone number in any common format, e.g. "+972 50-123 4567".

    Returns:
        Digits only, e.g. "0501234567", or None if it is not a phone number.
    """
    digits = re.sub(r"\D", "", str(value))
    if digits.startswith("972"):
        digits = "0" + digits[3:].lstrip("0")
    return digits if 9 <= len(digits) <= 15 else None


def show_date(value: str) -> str:
    """Format a date for the customer, e.g. "2027-01-10" -> "יום ראשון 10.01.2027"."""
    day = date.fromisoformat(value)
    return f"יום {DAYS[day.weekday()]} {day:%d.%m.%Y}"


class RestaurantChatbot:
    """The restaurant assistant. Use one object per conversation.

    Attributes:
        db_path: Path to the restaurant's SQLite file.
        restaurant_name: The restaurant's name, from the database.
        telegram_chat_id: The Telegram chat of this conversation, or None outside Telegram.
        phone: The user's phone number, once they gave it in this conversation.
        llm: The Gemini chat model, or None when no API key is set.
    """

    def __init__(self, db_path: str, model_name: str = "gemini-3.5-flash-lite",
                 telegram_chat_id: str = None, is_owner: bool = False):
        """Create a chatbot for one conversation.

        Args:
            db_path: Path to the restaurant's SQLite file.
            model_name: The Gemini model that understands the messages.
            telegram_chat_id: The Telegram chat, so n8n can send messages there.
            is_owner: True for the restaurant owner's chat: it may mark who arrived.
        """
        self.db_path = db_path
        self.telegram_chat_id = telegram_chat_id
        self.is_owner = is_owner
        details, _ = get_restaurant_details_and_hours(db_path)
        self.restaurant_name = details.get("name") or "המסעדה"
        self.phone = None
        self._reset()

        self.llm = None
        api_key = os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY")
        if api_key:
            self.llm = ChatGoogleGenerativeAI(model=model_name, api_key=api_key,
                                              max_retries=CHAT_RETRIES)

        self.classifier_prompt = ChatPromptTemplate.from_messages([
            ("system",
             "You are a router for a restaurant chatbot. "
             "Classify the user message into exactly one of these categories:\n"
             "  reservation   — user wants to book a table\n"
             "  update        — user wants to change an existing booking\n"
             "  cancellation  — user wants to cancel an existing booking\n"
             "  my_bookings   — user wants to see their existing bookings\n"
             "  menu          — questions about food, drinks, or prices\n"
             "  hours         — questions about the restaurant itself: its name, opening hours,\n"
             "                  address, phone, website or kashrut\n"
             "  goodbye       — the user is done for now: thanks, bye, that's all\n"
             "  general       — anything else\n"
             "If the message only answers the assistant's last question, "
             "return the category of the request in progress.\n"
             "Return ONLY the single category word. No punctuation, no explanation."),
            ("human", "{question}"),
        ])
        self.answer_prompt = ChatPromptTemplate.from_messages([
            ("system",
             "You are the assistant of the restaurant {restaurant}. "
             "Use only the provided context. "
             "If the context does not contain the answer, say you are not sure. "
             "Write prices as the number followed by ₪, e.g. 48 ₪. "
             "Reply briefly, in the same language as the question. "
             "Write plain text only: no Markdown, no asterisks, no headings. "
             "When you list dishes, put each dish on its own line, starting with '- '. "
             "A dish that is not vegetarian does not necessarily contain meat: "
             "go by its description. "
             "Mention allergies only if the user asks about them. Then never promise "
             "that a dish is safe: tell them to ask the staff."),
            ("human", "Question: {question}\n\nContext:\n{context}"),
        ])
        self.extract_prompt = ChatPromptTemplate.from_messages([
            ("system",
             "Extract details from the user message. Today is {today}. "
             "Return ONLY a JSON object with these keys:\n{fields}\n"
             "Use null for anything the user did not say in this message. Never guess.\n"
             "{situation}"),
            ("human", "{question}"),
        ])

    def _reset(self):
        """Forget the request in progress."""
        self.action = None        # The request in progress, e.g. "reservation".
        self.data = {}            # The details collected so far.
        self.asked = ""           # The last question the chatbot asked.
        self.confirming = False   # Waiting for "yes" or "no".
        self.notes_asked = False  # Already asked about a special request.
        self.email_asked = False  # Already asked for an email for the confirmation.
        self.choices = []         # Booking IDs shown to a customer as a numbered list.

    # ---------- Routing ----------

    def classify_question(self, question: str) -> str:
        """Classify the user's intent with Gemini.

        Args:
            question: The user's message.

        Returns:
            One of CATEGORIES. Without an API key, simple keywords decide
            between "menu", "hours" and "general".
        """
        if not self.llm:
            if any(word in question for word in ("תפריט", "מנה", "מנות", "מחיר", "menu")):
                return "menu"
            if any(word in question for word in ("שעות", "פתוח", "כתובת", "כשר", "שם", "טלפון",
                                                 "hours")):
                return "hours"
            return "general"

        if self.action:
            question = (
                f"Request in progress: {self.action}\nAssistant asked: {self.asked}\n"
                f"User message to classify: {question}"
            )
        chain = self.classifier_prompt | self.llm | StrOutputParser()
        result = chain.invoke({"question": question}).strip().lower()
        return result if result in CATEGORIES else "general"

    def answer(self, question: str) -> str:
        """Route one message and return the reply.

        Args:
            question: The user's message.

        Returns:
            The chatbot's reply, in Hebrew.
        """
        if self.is_owner and not self.action:
            reply = self.owner_command(question)
            if reply:
                return reply
        word = question.strip(" .!?,\n").lower()
        if self.action == "reservation" and (self.notes_asked or self.email_asked) \
                and not self.confirming and word in NO_NOTES:
            return self._handle_reservation()
        if self.action:
            if word in STOP or (self.confirming and word in NO):
                self._reset()
                return "בסדר, לא ביצעתי כלום. במה עוד לעזור?"
            if self.confirming and word in YES:
                return self._execute()

        category = "goodbye" if self._is_goodbye(question) else self.classify_question(question)
        if category == "goodbye":
            pending = self.action
            self._reset()
            return f"{GOODBYE}\n(הבקשה שהתחלנו לא בוצעה)" if pending else GOODBYE

        if self.action == "reservation" and category == "cancellation":
            self._reset()
            return (
                "עצרתי את ההזמנה החדשה, והיא לא נשמרה. "
                "כדי לבטל הזמנה קיימת, כתוב: תבטל את ההזמנה שלי"
            )
        if self.action and category == "general":
            category = self.action    # An answer to the chatbot's last question.
        if self.action == "reservation" and category == "update":
            category = "reservation"  # A correction to a booking that is not saved yet.

        if category in ("menu", "hours"):
            reply = self._answer_from_database(question, category)
            return f"{reply}\n\nנחזור לבקשה שלך: {self.asked}" if self.action else reply

        phone = self.data.get("phone")
        if category == "my_bookings" and self.action not in (None, "my_bookings") and phone:
            # A side question in the middle of a request: answer it, and keep the request.
            bookings = get_reservations_by_phone(self.db_path, phone, date.today().isoformat())
            lines = "\n".join(self._describe(b) for b in bookings) or "אין לך הזמנות פעילות."
            return f"ההזמנות שלך:\n{lines}\n\nנחזור לבקשה שלך: {self.asked}"

        if category == "general":
            if not self.llm:
                return "המפתח של Gemini לא נטען, ולכן אני לא יכול להזמין, לעדכן או לבטל."
            return (
                f"אני הבוט של {self.restaurant_name}. "
                "אני יכול להזמין שולחן, לעדכן או לבטל הזמנה, להציג את ההזמנות שלך, "
                "ולענות על שאלות על התפריט ושעות הפתיחה."
            )

        if category != self.action:
            # A new request starts with no details. In particular the phone number is
            # asked again, so a booking is never shown or changed by a number given
            # for another request (which may belong to someone else).
            self._reset()
            self.action = category

        problem = self._collect(question)
        if problem:
            return self._ask(problem)
        if category == "reservation":
            return self._handle_reservation()
        elif category == "update":
            return self._handle_update()
        elif category == "cancellation":
            return self._handle_cancellation()
        else:
            return self._handle_my_bookings()

    def owner_command(self, question: str) -> str | None:
        """Handle an owner command, without Gemini.

        "הגיע 5" or "לא הגיע 5 7" marks who arrived, for the summaries.
        "הזמנות היום" lists today's bookings with their marks.

        Args:
            question: The owner's message.

        Returns:
            The reply, or None if the message is not an owner command.
        """
        text = question.strip(" .!?")
        if is_today_command(text):
            return self._today_for_owner()
        match = ATTENDANCE_COMMAND.match(text)
        if not match:
            return None
        command = match.group(1)
        attendance = (None if command in CLEAR_MARK_COMMANDS
                      else "no_show" if command.startswith("לא") else "arrived")
        numbers = re.findall(r"\d+", match.group(2))
        if not numbers:
            return f"איזו הזמנה? כתוב {command} ואת מספר ההזמנה. את המספרים אפשר לראות ב: הזמנות היום"
        day_end = self._current_day_end()
        lines = []
        for number in numbers:
            booking = get_reservation(self.db_path, int(number))
            if not booking:
                lines.append(f"⚠️ לא מצאתי הזמנה פעילה מספר {number}")
                continue
            moment = datetime.fromisoformat(f"{booking['date']} {booking['time']}")
            if attendance and moment > day_end:
                # A future booking cannot have arrived yet: probably the wrong number.
                lines.append(f"⚠️ הזמנה {number} היא ל{show_date(booking['date'])} בשעה "
                             f"{booking['time']}. אפשר לסמן רק הזמנות של היום או שכבר עברו.")
                continue
            set_attendance(self.db_path, int(number), attendance)
            who = f"הזמנה {number} של {booking['customer_name']}, {booking['party_size']} סועדים"
            if attendance:
                lines.append(f"✔️ {who}, סומנה: {ATTENDANCE_NAMES[attendance]}")
            else:
                lines.append(f"↩️ הסימון של {who}, נמחק")
        return "\n".join(lines)

    @staticmethod
    def _current_day_end() -> datetime:
        """Return when the current day ends for the summaries: the next SUMMARY_HOUR."""
        now = datetime.now()
        end = now.replace(hour=SUMMARY_HOUR, minute=0, second=0, microsecond=0)
        return end if end > now else end + timedelta(days=1)

    def _today_for_owner(self) -> str:
        """List the bookings of the current day (until SUMMARY_HOUR) with their marks."""
        end = self._current_day_end()
        bookings = [b for b in get_bookings_between(self.db_path, end - timedelta(days=1), end)
                    if b["status"] == "confirmed"]
        if not bookings:
            return "אין הזמנות פעילות להיום."
        icons = {"arrived": "✅", "no_show": "🚫", None: "⏳"}
        marked = sum(1 for b in bookings if b.get("attendance"))
        guests = sum(b["party_size"] for b in bookings)
        lines = [f"📅 הזמנות להיום, {show_date(service_day(bookings[0]))}",
                 f"{len(bookings)} הזמנות, {guests} סועדים. סומנו {marked} מתוך {len(bookings)}", ""]
        for b in bookings:
            lines.append(f"{icons[b.get('attendance')]} הזמנה {b['id']}, בשעה {b['time']}, "
                         f"{b['customer_name']}, {b['party_size']} סועדים, {AREAS[b['area']][0]}")
        # The example uses a booking that still needs a mark, so it can be copied as is.
        example = next((b["id"] for b in bookings if not b.get("attendance")), bookings[0]["id"])
        lines += ["", "✅ הגיעו  🚫 לא הגיעו  ⏳ עוד לא סומן", "",
                  "לסימון, כותבים פעולה ומספר הזמנה:",
                  f"הגיע {example}", f"לא הגיע {example}", f"מחק סימון {example}"]
        return "\n".join(lines)

    @staticmethod
    def _is_goodbye(question: str) -> bool:
        """Return True when every word of the message is a goodbye word.

        For example "זהו לבינתיים, תודה" is a goodbye, but
        "תודה, אני רוצה להזמין שולחן" is not.
        """
        words = re.findall(r"\w+", question.lower())
        return bool(words) and all(word in GOODBYE_WORDS for word in words)

    def _ask(self, text: str, confirming: bool = False) -> str:
        """Ask the user a question, and remember it until they answer.

        Args:
            text: The question.
            confirming: True when the question waits for "yes" or "no".

        Returns:
            The question, as the reply to send.
        """
        self.asked = text
        self.confirming = confirming
        return text

    # ---------- Questions about the menu and the restaurant ----------

    def _answer_from_database(self, question: str, category: str) -> str:
        """Answer a question about the menu or the restaurant from the database.

        Args:
            question: The user's message.
            category: "menu" or "hours".

        Returns:
            Gemini's answer based on the matching rows, or the rows themselves
            when there is no API key.
        """
        if category == "menu":
            rows = get_menu_items(self.db_path, **self._menu_filters(question))
            context = "\n".join(
                f"- {row['item_name']} ({row['category']}): {row['description']} | "
                f"{row['price']:.0f} ₪ | "
                f"{'vegetarian' if row['is_vegetarian'] else 'not vegetarian'}, "
                f"{'spicy' if row['is_spicy'] else 'not spicy'}"
                for row in rows
            ) or "No dish on the menu matches this request."
        else:
            details, hours = get_restaurant_details_and_hours(self.db_path)
            context = "\n".join(
                [f"{key}: {value}" for key, value in details.items() if key != "id"]
                + [f"יום {row['day_of_week']}: {row['open_time']}-{row['close_time']} "
                   f"{row['notes']}".strip() for row in hours]
                + [self._now_line()]
            )
        if not self.llm:
            return context
        chain = self.answer_prompt | self.llm | StrOutputParser()
        reply = chain.invoke({"question": question, "context": context,
                              "restaurant": self.restaurant_name})
        return self._plain_text(reply)

    @staticmethod
    def _plain_text(text: str) -> str:
        """Remove Markdown marks the model may add anyway: chats show them as raw symbols."""
        text = re.sub(r"\*\*|__", "", text)
        return re.sub(r"(?m)^#+\s*", "", text)

    def _now_line(self) -> str:
        """Tell the model what day and time it is, and whether the restaurant is open now.

        Without it, "until when are you open today?" cannot be answered.
        """
        now = datetime.now()
        line = f"עכשיו: יום {DAYS[now.weekday()]} {now:%d.%m.%Y}, השעה {now:%H:%M}."
        today = self._opening_hours(now.date().isoformat())
        yesterday = self._opening_hours((now.date() - timedelta(days=1)).isoformat())
        time_now = now.strftime("%H:%M")
        open_now = bool(today and self._is_open(
            [[s, e] for s, e in today["ranges"] if s < e or time_now >= s], time_now))
        # After midnight, the restaurant may still be open from the day before.
        open_now = open_now or bool(yesterday and any(
            e <= s and time_now < e for s, e in yesterday["ranges"]))
        return line + (" המסעדה פתוחה עכשיו." if open_now else " המסעדה סגורה עכשיו.")

    def _menu_filters(self, question: str) -> dict:
        """Turn a menu question into filters for get_menu_items.

        For example "מה יש צמחוני עד 50 שקל?" -> {"vegetarian": True, "max_price": 50.0}.

        Args:
            question: The user's message.

        Returns:
            Keyword arguments for get_menu_items. Empty without an API key.
        """
        if not self.llm:
            return {}
        categories = get_menu_categories(self.db_path)
        found = self._extract(
            question,
            "vegetarian (true only if the user wants vegetarian food), "
            "spicy (true = wants spicy, false = wants not spicy), "
            "max_price (number), "
            f"category (one of: {', '.join(categories)})",
        )
        filters = {}
        if found.get("vegetarian") is True:
            filters["vegetarian"] = True
        if isinstance(found.get("spicy"), bool):
            filters["spicy"] = found["spicy"]
        if found.get("category") in categories:
            filters["category"] = found["category"]
        elif filters:
            # "What is vegetarian / spicy / cheap?" asks about food, not drinks.
            filters["food_only"] = True
        try:
            filters["max_price"] = float(found["max_price"])
        except (KeyError, TypeError, ValueError):
            pass
        return filters

    # ---------- Collecting and checking details ----------

    def _extract(self, question: str, fields: str, situation: str = "") -> dict:
        """Ask Gemini to pull details out of a message, as JSON.

        Args:
            question: The user's message.
            fields: The keys to return, with a short description of each.
            situation: Extra context, such as the request in progress.

        Returns:
            The details Gemini found, or {} if its answer was not valid JSON.
        """
        chain = self.extract_prompt | self.llm | StrOutputParser()
        raw = chain.invoke({
            "question": question,
            "fields": fields,
            "situation": situation,
            "today": date.today().strftime("%A %Y-%m-%d"),
        })
        try:
            return json.loads(raw[raw.index("{"): raw.rindex("}") + 1])
        except ValueError:
            return {}

    def _collect(self, question: str) -> str | None:
        """Add the details from this message to self.data, after checking them.

        Args:
            question: The user's message.

        Returns:
            A question to ask when a detail is not valid, or None.
        """
        found = self._extract(
            question,
            "customer_name, phone, date (YYYY-MM-DD), time (HH:MM, 24-hour), "
            "party_size (integer, total number of guests), "
            "area (inside, outside or bar), "
            "notes (special requests: allergy, birthday, high chair and so on), "
            "no_special_request (true only if the user says there is no special request, "
            "e.g. 'ללא אירוע מיוחד', 'בלי בקשות', 'אין בקשה'), "
            "email (the customer's email address), "
            "reservation_id (integer)",
            f"Request in progress: {self.action}. Known so far: "
            f"{json.dumps(self.data, ensure_ascii=False)}. "
            f"The assistant asked: {self.asked or 'nothing yet'}\n"
            "A date without a year is the nearest such date from today on. "
            "For an update, date, time, party_size and area are the NEW values. "
            "reservation_id is only a number the user calls the booking number, "
            "or a bare number given when asked for it. If the assistant showed a numbered "
            "list of bookings and the user picks one by its date, time or position, "
            "return its number in that list.",
        )
        if found.pop("no_special_request", None) is True and not found.get("notes"):
            self.notes_asked = True  # Already answered: do not ask about a special request.
        new = {key: value for key, value in found.items() if value not in (None, "")}
        problem = None

        if "party_size" in new:
            try:
                new["party_size"] = int(new["party_size"])
                if new["party_size"] < 1:
                    raise ValueError
            except (TypeError, ValueError):
                del new["party_size"]
                problem = "לכמה סועדים? אפשר לכתוב מספר."
        if "date" in new:
            try:
                new["date"] = self._next_year_if_needed(
                    date.fromisoformat(str(new["date"])), question).isoformat()
                if new["date"] < date.today().isoformat():
                    del new["date"]
                    problem = "התאריך הזה כבר עבר. לאיזה תאריך?"
            except ValueError:
                del new["date"]
                problem = "לא הבנתי את התאריך. אפשר לכתוב אותו שוב?"
        if "time" in new:
            try:
                new["time"] = datetime.strptime(str(new["time"]), "%H:%M").strftime("%H:%M")
            except ValueError:
                del new["time"]
                problem = "לא הבנתי את השעה. אפשר לכתוב אותה שוב?"
        if not new.get("email"):
            # An email address can be found without Gemini.
            match = EMAIL_PATTERN.search(question)
            if match:
                new["email"] = match.group(0)
        if "email" in new:
            match = EMAIL_PATTERN.fullmatch(str(new["email"]).strip())
            if match:
                new["email"] = match.group(0).lower()
            else:
                del new["email"]
                problem = "כתובת המייל לא נראית תקינה. אפשר לכתוב אותה שוב?"
        if "phone" in new:
            new["phone"] = normalize_phone(new["phone"])
            if not new["phone"]:
                del new["phone"]
                problem = "מספר הטלפון לא נראה תקין. אפשר לכתוב אותו שוב?"
        if "area" in new and new["area"] not in AREAS:
            names = {name: area for area, (name, _) in AREAS.items()}
            new["area"] = names.get(new["area"])
            if not new["area"]:
                del new["area"]
        for key in ("customer_name", "notes"):
            if key in new:
                new[key] = str(new[key])

        self.data.update(new)
        return problem

    @staticmethod
    def _next_year_if_needed(day: date, question: str) -> date:
        """Fix a past date when the user gave no year, e.g. "31.12" -> the coming 31.12.

        The model sometimes fills in last year instead of the coming one. A date
        whose year the user wrote, or that is older than last year, is left as it
        is and refused later as a past date.
        """
        today = date.today()
        if day >= today or str(day.year) in question or day.year < today.year - 1:
            return day
        for year in (today.year, today.year + 1):
            try:
                candidate = day.replace(year=year)
            except ValueError:  # 29 February in a year without it.
                continue
            if candidate >= today:
                return candidate
        return day

    def _opening_hours(self, day: str) -> dict | None:
        """Return the restaurant's opening hours on a day, from the database.

        Args:
            day: The day, as YYYY-MM-DD.

        Returns:
            {"closed": bool, "ranges": [["17:00", "22:00"]]}, or None when the
            database has no valid hours for that day.
        """
        name = DAYS[date.fromisoformat(day).weekday()]
        _, hours = get_restaurant_details_and_hours(self.db_path)
        row = next((row for row in hours if row["day_of_week"] == name), None)
        if not row:
            return None
        try:
            start = datetime.strptime(row["open_time"], "%H:%M").strftime("%H:%M")
            end = datetime.strptime(row["close_time"], "%H:%M").strftime("%H:%M")
        except (TypeError, ValueError):
            # Anything that is not a time, e.g. "סגור", means closed that day.
            return {"closed": True, "ranges": []}
        return {"closed": False, "ranges": [[start, end]]}

    @staticmethod
    def _is_open(ranges: list, time: str) -> bool:
        """Return True if the time is inside one of the opening periods.

        A period that ends at or before its start, e.g. 18:00-02:00, closes after midnight.
        """
        for start, end in ranges:
            if start < end and start <= time < end:
                return True
            if end <= start and (time >= start or time < end):
                return True
        return False

    def _can_book_at(self, ranges: list, time: str) -> bool:
        """Return True if a booking can start at this time.

        The restaurant must be open at the start, and still open
        LAST_BOOKING_MINUTES later.
        """
        later = (datetime.strptime(time, "%H:%M")
                 + timedelta(minutes=LAST_BOOKING_MINUTES - 1)).strftime("%H:%M")
        return self._is_open(ranges, time) and self._is_open(ranges, later)

    def _check_table(self, booking: dict, ignore_id: int = None) -> str | None:
        """Check the opening hours and the free seats for a booking.

        Args:
            booking: The booking details: date, time, party_size and maybe area.
            ignore_id: The booking being updated, so its own seats are not counted.

        Returns:
            A question to ask the user, or None if the booking is possible.
        """
        day, time, guests = booking["date"], booking["time"], booking["party_size"]
        restaurant = self.restaurant_name

        if guests > MAX_PARTY_SIZE:
            self.data.pop("party_size", None)
            return (
                f"לקבוצה של יותר מ-{MAX_PARTY_SIZE} סועדים צריך להתקשר ישירות ל-{restaurant}. "
                "להמשיך עם מספר קטן יותר?"
            )

        name = DAYS[date.fromisoformat(day).weekday()]
        hours = self._opening_hours(day)
        if hours and hours["closed"]:
            self.data.pop("date", None)
            return f"ביום {name} {restaurant} סגורה. איזה יום אחר מתאים?"
        if hours and not self._can_book_at(hours["ranges"], time):
            self.data.pop("time", None)
            periods = " ו-".join(f"{start}-{end}" for start, end in hours["ranges"])
            return (
                f"ביום {name} {restaurant} פתוחה בשעות {periods}, "
                f"וההזמנה האחרונה היא {LAST_BOOKING_MINUTES} דקות לפני הסגירה. "
                "איזו שעה מתאימה?"
            )
        wanted = datetime.fromisoformat(f"{day} {time}")
        if wanted < datetime.now():
            self.data.pop("time", None)
            return "השעה הזו כבר עברה. איזו שעה מתאימה?"

        free = get_free_seats(self.db_path, day, time, ignore_id)
        fitting = [area for area in AREAS if free[area] >= guests]
        area = booking.get("area")
        if area in fitting:
            return None

        if fitting:
            options = ", ".join(f"{AREAS[a][0]} ({free[a]} מקומות)" for a in fitting)
            start = f"{AREAS[area][0]} אין מספיק מקום בשעה {time}. " if area else ""
            self.data.pop("area", None)
            return f"{start}איפה תרצה לשבת? פנוי: {options}"

        # No area has room: offer nearby times on the same day.
        others = []
        for minutes in (-30, 30, -60, 60, -90, 90, -120, 120):
            other = wanted + timedelta(minutes=minutes)
            other_time = other.strftime("%H:%M")
            if (other.date() == wanted.date() and other >= datetime.now()
                    and (not hours or self._can_book_at(hours["ranges"], other_time))
                    and max(get_free_seats(self.db_path, day, other_time, ignore_id).values())
                    >= guests):
                others.append(other_time)
        self.data.pop("time", None)
        if others:
            return (
                f"בשעה {time} אין מקום ל-{guests} סועדים. "
                f"יש מקום ב: {', '.join(sorted(others[:3]))}. מה מתאים?"
            )
        self.data.pop("date", None)
        return f"ב{show_date(day)} אין מקום בשעות האלה. איזה תאריך ושעה אחרים מתאימים?"

    def _find_booking(self) -> dict | str:
        """Find the user's booking by phone number.

        Returns:
            The booking, or a question to ask: for the phone number, or which
            booking when there are several.
        """
        number = str(self.data.get("reservation_id", ""))
        if number:
            # Bookings from the first version have no phone, so they are found by number.
            for booking in get_reservations(self.db_path):
                if str(booking["id"]) == number and not booking["contact"]:
                    return booking

        if not self.data.get("phone"):
            return "מה מספר הטלפון שבהזמנה?"
        bookings = get_reservations_by_phone(
            self.db_path, self.data["phone"], date.today().isoformat()
        )
        if not bookings:
            del self.data["phone"]
            self.data.pop("reservation_id", None)
            return "לא מצאתי הזמנה פעילה עם הטלפון הזה. יש טלפון אחר?"
        if number and self.choices and not self.is_owner:
            # A customer picks from the numbered list, not by the internal booking ID.
            position = int(number) if number.isdigit() else 0
            chosen = self.choices[position - 1] if 1 <= position <= len(self.choices) else None
            for booking in bookings:
                if booking["id"] == chosen:
                    return booking
            del self.data["reservation_id"]
            start = "אין מספר כזה ברשימה. "
        elif number:
            for booking in bookings:
                if str(booking["id"]) == number:
                    return booking
            del self.data["reservation_id"]
            start = f"לא מצאתי אצלך הזמנה פעילה מספר {number}. "
        elif len(bookings) == 1:
            return bookings[0]
        else:
            start = ""
        if self.is_owner:
            lines = "\n".join(self._describe(booking) for booking in bookings)
            return f"{start}מה מספר ההזמנה?\n{lines}"
        self.choices = [booking["id"] for booking in bookings]
        lines = "\n".join(f"{position}. {self._describe(booking)}"
                          for position, booking in enumerate(bookings, start=1))
        return f"{start}איזו הזמנה? כתוב את המספר שלה ברשימה:\n{lines}"

    def _describe(self, booking: dict, with_id: bool = None) -> str:
        """Describe a booking in one readable line.

        Args:
            booking: The booking.
            with_id: Start with the booking number. By default only the owner sees it:
                customers do not need the restaurant's internal numbers.
        """
        parts = [
            booking["customer_name"],
            f"{show_date(booking['date'])} בשעה {booking['time']}",
            f"{booking['party_size']} סועדים",
            AREAS[booking["area"]][0],
        ]
        if booking.get("notes"):
            parts.append(f"בקשה: {booking['notes']}")
        if with_id is None:
            with_id = self.is_owner
        start = f"הזמנה {booking['id']}: " if with_id and booking.get("id") else ""
        return start + ", ".join(parts)

    # ---------- Handling each request ----------

    def _handle_reservation(self) -> str:
        """Collect the missing details, check the table, and ask for confirmation."""
        required = {
            "customer_name": "שם",
            "date": "תאריך",
            "time": "שעה",
            "party_size": "מספר סועדים",
            "phone": "טלפון",
        }
        missing = [label for key, label in required.items() if not self.data.get(key)]
        if missing:
            return self._ask(f"כדי להזמין שולחן חסר לי: {', '.join(missing)}.")

        problem = self._check_table(self.data)
        if problem:
            return self._ask(problem)

        warning = ""
        for other in get_reservations_by_phone(self.db_path, self.data["phone"], self.data["date"]):
            if other["date"] != self.data["date"]:
                continue
            if other["time"] == self.data["time"]:
                # The same day and time again is almost always a mistake: do not book twice.
                self._reset()
                return (
                    "כבר יש לך הזמנה ביום ובשעה האלה.\n"
                    "אם רוצים לשנות אותה, כתוב: תעדכן את ההזמנה שלי"
                )
            warning = f"\n\n⚠️ כבר יש לך הזמנה באותו יום, בשעה {other['time']}"
            break
        if not self.data.get("notes") and not self.notes_asked:
            # The special request is a separate question, before the confirmation.
            self.notes_asked = True
            return self._ask(
                "יש בקשה מיוחדת? למשל אלרגיה, יום הולדת או כיסא לתינוק. "
                "אם אין, כתוב: אין"
            )
        if not self.data.get("email") and not self.email_asked:
            # An email for the confirmation is optional.
            self.email_asked = True
            return self._ask(
                "לאיזה מייל לשלוח אישור על ההזמנה? אם לא צריך, כתוב: אין"
            )
        return self._ask(
            f"לאשר את ההזמנה ב-{self.restaurant_name}?\n\n"
            f"{self._summary(self.data)}{warning}\n\n"
            "כתוב כן כדי לאשר, או לא כדי לבטל.",
            confirming=True,
        )

    @staticmethod
    def _summary(booking: dict) -> str:
        """Describe a booking one detail per line, for the confirmation question."""
        lines = [
            f"שם: {booking['customer_name']}",
            f"תאריך: {show_date(booking['date'])}",
            f"שעה: {booking['time']}",
            f"סועדים: {booking['party_size']}",
            f"מקום ישיבה: {AREAS[booking['area']][0]}",
        ]
        if booking.get("notes"):
            lines.append(f"בקשה מיוחדת: {booking['notes']}")
        lines.append(f"טלפון: {booking['phone']}")
        if booking.get("email"):
            lines.append(f"מייל: {booking['email']}")
        return "\n".join(lines)

    def _handle_update(self) -> str:
        """Find the booking, check the new details, and ask for confirmation."""
        booking = self._find_booking()
        if isinstance(booking, str):
            return self._ask(booking)
        self.data["reservation_id"] = booking["id"]

        changes = self._changes(booking)
        if not changes:
            return self._ask(
                f"{self._describe(booking)}\n"
                "מה לשנות? אפשר לשנות סועדים, תאריך, שעה, מקום ישיבה או בקשה מיוחדת."
            )
        problem = self._check_table({**booking, **changes}, ignore_id=booking["id"])
        if problem:
            return self._ask(problem)
        return self._ask(
            f"לעדכן את ההזמנה?\n{self._describe(booking)}\n\n"
            f"{self._changes_text(booking, changes)}\n\n"
            "כתוב כן כדי לאשר, או לא כדי לבטל.",
            confirming=True,
        )

    def _changes(self, booking: dict) -> dict:
        """Return the details the user gave that differ from the booking."""
        keys = ("party_size", "date", "time", "area", "notes")
        return {k: self.data[k] for k in keys if self.data.get(k) not in (None, booking[k])}

    @staticmethod
    def _changes_text(booking: dict, changes: dict) -> str:
        """Describe what changed, from the old value to the new one, one line per detail.

        Sent to n8n for the update message.
        """
        def day(value):
            return f"{date.fromisoformat(value):%d.%m.%Y}"

        def area(value):
            return AREAS[value][0] if value in AREAS else value

        lines = []
        if "date" in changes:
            lines.append(f"במקום בתאריך {day(booking['date'])}, ההזמנה עכשיו בתאריך {day(changes['date'])}")
        if "time" in changes:
            lines.append(f"במקום בשעה {booking['time']}, ההזמנה עכשיו בשעה {changes['time']}")
        if "party_size" in changes:
            lines.append(f"כמות המוזמנים השתנתה מ-{booking['party_size']} ל-{changes['party_size']}")
        if "area" in changes:
            lines.append(f"מקום הישיבה השתנה: במקום {area(booking['area'])}, עכשיו {area(changes['area'])}")
        if "notes" in changes:
            if booking.get("notes"):
                lines.append(f"הבקשה המיוחדת השתנתה מ\"{booking['notes']}\" ל\"{changes['notes']}\"")
            else:
                lines.append(f"נוספה בקשה מיוחדת: {changes['notes']}")
        return "\n".join(lines)

    def _handle_cancellation(self) -> str:
        """Find the booking, and ask for confirmation."""
        booking = self._find_booking()
        if isinstance(booking, str):
            return self._ask(booking)
        self.data["reservation_id"] = booking["id"]
        return self._ask(f"לבטל? {self._describe(booking)}", confirming=True)

    def _handle_my_bookings(self) -> str:
        """Show the user's upcoming bookings."""
        if not self.data.get("phone"):
            return self._ask("מה מספר הטלפון שבהזמנה?")
        phone = self.data["phone"]
        bookings = get_reservations_by_phone(self.db_path, phone, date.today().isoformat())
        self._reset()
        if not bookings:
            return "לא מצאתי הזמנות פעילות עם הטלפון הזה."
        self.phone = phone
        return "ההזמנות שלך:\n" + "\n".join(self._describe(b) for b in bookings)

    def _execute(self) -> str:
        """The user said yes: check once more, save, and notify n8n."""
        action, data = self.action, self.data

        if action == "reservation":
            # Check again: someone may have taken the seats in the meantime.
            problem = self._check_table(data)
            if problem:
                return self._ask(problem)
            booking = {key: data[key] for key in
                       ("customer_name", "date", "time", "party_size", "area")}
            booking.update(contact=data["phone"], notes=data.get("notes"),
                           restaurant=self.restaurant_name, email=data.get("email"),
                           telegram_chat_id=self.telegram_chat_id)
            booking["id"] = book_reservation(self.db_path, **booking)
            log_event(self.db_path, booking["id"], "reservation",
                      self._describe(booking, with_id=True))
            self.phone = data["phone"]
            self._notify_n8n(booking, "reservation")
            self._reset()
            return f"ההזמנה נשמרה! {self._describe(booking)}"

        booking = next((b for b in get_reservations(self.db_path)
                        if b["id"] == data["reservation_id"]), None)
        if not booking:
            self._reset()
            return "ההזמנה הזו כבר לא פעילה."
        if self.telegram_chat_id and booking.get("telegram_chat_id") != self.telegram_chat_id:
            # Updated or cancelled from Telegram: send this booking's messages there from now on.
            set_telegram_chat(self.db_path, booking["id"], self.telegram_chat_id)
            booking["telegram_chat_id"] = self.telegram_chat_id

        if action == "update":
            changes = self._changes(booking)
            problem = self._check_table({**booking, **changes}, ignore_id=booking["id"])
            if problem:
                return self._ask(problem)
            update_reservation(self.db_path, booking["id"], **changes)
            updated = {**booking, **changes}
            log_event(self.db_path, booking["id"], "update",
                      f"הזמנה {booking['id']}, {booking['customer_name']}: "
                      + "; ".join(self._changes_text(booking, changes).splitlines()))
            # For n8n: the new details, and what changed.
            self._notify_n8n(
                {**{key: updated[key] for key in BOOKING_KEYS},
                 "changed": sorted(changes),
                 "original_date": booking["date"],
                 "changes_text": self._changes_text(booking, changes)},
                "update",
            )
            self._reset()
            return f"ההזמנה עודכנה! {self._describe(updated)}"

        cancel_reservation(self.db_path, booking["id"])
        log_event(self.db_path, booking["id"], "cancellation",
                  self._describe(booking, with_id=True))
        self._notify_n8n({key: booking[key] for key in BOOKING_KEYS}, "cancellation")
        self._reset()
        if self.is_owner:
            return f"הזמנה מספר {booking['id']} בוטלה."
        return f"ההזמנה בוטלה: {self._describe(booking)}"

    # ---------- Notifying n8n ----------

    def _notify_n8n(self, data: dict, event: str):
        """POST an event to the n8n webhook. A failure here must not break the chatbot.

        Args:
            data: The booking details.
            event: "reservation", "update", "cancellation" or "reminder".
        """
        url = os.getenv("N8N_WEBHOOK_URL")
        if not url:
            return
        payload = {**data, "event": event, "restaurant": self.restaurant_name}
        if data.get("area") in AREAS:
            # The seating area in Hebrew, for the messages in n8n.
            payload["area_name"] = AREAS[data["area"]][0]
        headers = {"Content-Type": "application/json"}
        secret = os.getenv("N8N_WEBHOOK_SECRET")
        if secret:
            # n8n accepts only requests with this secret (Header Auth on the Webhook node).
            headers[WEBHOOK_SECRET_HEADER] = secret
        def post():
            try:
                request = urllib.request.Request(
                    url,
                    data=json.dumps(payload).encode("utf-8"),
                    headers=headers,
                    method="POST",
                )
                urllib.request.urlopen(request, timeout=5).close()
            except Exception as error:
                print(f"n8n notification failed: {error}")

        # In the background, so the chatbot's own reply is sent first and is not delayed.
        threading.Thread(target=post, daemon=True).start()


# ---------- Reminders ----------

def send_reminders(db_path: str, sender: RestaurantChatbot):
    """Send a reminder event to n8n for every booking whose reminder is due.

    Args:
        db_path: Path to the restaurant's SQLite file.
        sender: A chatbot, used only to send the events.
    """
    for booking in get_reminders(db_path):
        # Mark first, and send only if the mark succeeded, so no reminder is sent twice.
        if mark_reminder_sent(db_path, booking["id"]):
            sender._notify_n8n({key: booking[key] for key in BOOKING_KEYS}, "reminder")


def summary_periods(now: datetime) -> dict:
    """Return the latest daily and weekly summary periods that ended by now.

    Args:
        now: The current time.

    Returns:
        {"daily": (start, end), "weekly": (start, end)}. A daily period is the 24 hours
        up to the latest SUMMARY_HOUR; a weekly one is the 7 days up to the latest
        SUMMARY_HOUR on WEEKLY_SUMMARY_DAY.
    """
    daily_end = now.replace(hour=SUMMARY_HOUR, minute=0, second=0, microsecond=0)
    if daily_end > now:
        daily_end -= timedelta(days=1)
    weekly_end = daily_end
    while weekly_end.weekday() != WEEKLY_SUMMARY_DAY:
        weekly_end -= timedelta(days=1)
    return {
        "daily": (daily_end - timedelta(days=1), daily_end),
        "weekly": (weekly_end - timedelta(days=7), weekly_end),
    }


def send_summaries(db_path: str, sender: RestaurantChatbot, now: datetime = None):
    """Send the owner's daily and weekly summaries to n8n when they are due.

    Each summary is sent once. Nothing is sent when OWNER_EMAIL is not set.

    Args:
        db_path: Path to the restaurant's SQLite file.
        sender: A chatbot, used only to send the events.
        now: The current time. Tests pass a fixed value.
    """
    owner_email = os.getenv("OWNER_EMAIL")
    if not owner_email:
        return
    now = now or datetime.now()
    for kind, (start, end) in summary_periods(now).items():
        if now - end > timedelta(hours=CATCH_UP_HOURS):
            continue  # Too late: the computer was off for too long.
        if not claim_summary(db_path, kind, end):
            continue  # Already sent.
        summary = build_summary(db_path, kind, start, end, sender.restaurant_name)
        sender._notify_n8n({
            "owner_email": owner_email,
            "subject": summary["subject"],
            "summary_text": summary["text"],
            "summary_html": summary["html"],
            "stats": summary["stats"],
            "period_start": start.strftime("%Y-%m-%d %H:%M"),
            "period_end": end.strftime("%Y-%m-%d %H:%M"),
        }, f"{kind}_summary")


def reminder_loop(db_path: str):
    """Once a minute, forever: send due reminders to customers.

    Run it in a background thread. Automatic owner summaries are turned off
    (see the comment below).
    """
    sender = RestaurantChatbot(db_path)
    while True:
        try:
            send_reminders(db_path, sender)

            # Owner summaries (optional, turned off):
            # Sends the owner a daily summary every night at 22:00 and a weekly
            # summary on Saturday night, by email through n8n. The summary covers
            # bookings, arrivals, no-shows, cancellations and tomorrow's bookings.
            # It is turned off on purpose: I don't need an email every day.
            # The feature itself still works and is tested. To turn it on,
            # remove the # from the next line. To send one summary by hand:
            #     py test_n8n.py daily_summary
            # send_summaries(db_path, sender)
        except Exception as error:
            print(f"reminder check failed: {error}")
        time.sleep(60)


# ---------- Running in the terminal ----------

if __name__ == "__main__":
    FOLDER = Path(__file__).parent
    DB_PATH = str(FOLDER / "my_restaurant.sqlite")
    load_dotenv(FOLDER / ".env")
    initialize_database(DB_PATH)
    threading.Thread(target=reminder_loop, args=(DB_PATH,), daemon=True).start()
    bot = RestaurantChatbot(DB_PATH)

    if bot.llm:
        print("המפתח של Gemini נטען")
    else:
        print("לא נמצא מפתח. בקובץ .env צריכה להיות שורה שמתחילה ב: GOOGLE_API_KEY=")
    print("הצ'אטבוט מוכן. כדי לצאת, כתוב: יציאה")
    while True:
        message = input("אתה: ").strip()
        if message.strip(" .!").endswith("יציאה"):
            break
        if message:
            try:
                print("בוט:", bot.answer(message))
            except Exception as error:
                print("שגיאה:", error)
