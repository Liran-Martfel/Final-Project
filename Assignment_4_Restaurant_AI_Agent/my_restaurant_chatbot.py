"""הצ'אטבוט: עונה על שאלות, ומזמין, מעדכן, מציג ומבטל הזמנות.

המסלול של כל הודעה:
answer -> classify_question -> פונקציית _handle_... -> אישור של המשתמש -> _execute
"""

import json
import os
import re
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
import threading
import time
from dotenv import load_dotenv
from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import ChatPromptTemplate
from langchain_google_genai import ChatGoogleGenerativeAI

from my_restaurant_db import (
    AREAS,
    DAYS,
    book_reservation,
    cancel_reservation,
    get_free_seats,
    get_menu_items,
    get_reservations,
    get_reservations_by_phone,
    get_restaurant_details_and_hours,
    initialize_database,
    update_reservation,
    get_reminders,
    mark_reminder_sent,
)

# מופיע לפני תשובה שנלקחה מנתוני הדוגמה במסד, ולא מחיפוש באינטרנט
DB_FALLBACK_NOTE = "המידע נלקח ממאגר המידע ולא מהאינטרנט, הזמנה בפועל לא בוצעה"
# לחיפוש באינטרנט: מודל שבחשבון החינמי אפשר להפעיל בו Google Search
SEARCH_MODEL = "gemini-2.5-flash"
MAX_PARTY_SIZE = 12  # קבוצה גדולה יותר מופנית לטלפון של המסעדה
ACTIONS = {"reservation", "update", "cancellation", "my_bookings"}
CATEGORIES = ACTIONS | {"menu", "hours", "general"}

YES = {"כן", "מאשר", "מאשרת", "אישור", "לאשר", "אשר", "כן בבקשה", "בטח",
       "סבבה", "אוקיי", "אוקי", "yes", "ok"}
NO = {"לא", "לא תודה", "no"}
# תשובות לשאלה "יש בקשה מיוחדת?" שאומרות שאין
NO_NOTES = {"אין", "ללא", "לא", "לא תודה", "אין צורך", "אין בקשה", "בלי", "no", "none"}
STOP = {"עזוב", "עזבי", "לא משנה", "עצור", "stop"}


def normalize_phone(value):
    """'+972 50-123 4567' -> '0501234567'. Return None if it is not a phone number."""
    digits = re.sub(r"\D", "", str(value))
    if digits.startswith("972"):
        digits = "0" + digits[3:].lstrip("0")
    return digits if 9 <= len(digits) <= 15 else None


def show_date(value: str):
    """'2027-01-10' -> 'יום ראשון 10.01.2027'."""
    day = date.fromisoformat(value)
    return f"יום {DAYS[day.weekday()]} {day:%d.%m.%Y}"


class RestaurantChatbot:
    """Restaurant assistant backed by SQLite. Use one object per conversation."""

    def __init__(self, db_path: str, model_name: str = "gemini-3.5-flash-lite"):
        self.db_path = db_path
        self.phone = None    # הטלפון של המשתמש, אחרי שמסר אותו בשיחה
        self.restaurant = None          # המסעדה שהמשתמש שואל על התפריט שלה
        self.pending_menu_question = None  # שאלה שמחכה לשם של מסעדה
        self.pending_category = None       # menu או hours
        self.hours_cache = {}              # (מסעדה, יום בשבוע) -> שעות הפתיחה מהאינטרנט
        self._reset()

        self.llm = None
        self.search_llm = None
        api_key = os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY")
        if api_key:
            self.llm = ChatGoogleGenerativeAI(model=model_name, api_key=api_key)
            self.search_llm = ChatGoogleGenerativeAI(model=SEARCH_MODEL, api_key=api_key)

        self.classifier_prompt = ChatPromptTemplate.from_messages([
            ("system",
             "You are a router for a restaurant chatbot. "
             "Classify the user message into exactly one of these categories:\n"
             "  reservation   — user wants to book a table\n"
             "  update        — user wants to change an existing booking\n"
             "  cancellation  — user wants to cancel an existing booking\n"
             "  my_bookings   — user wants to see their existing bookings\n"
             "  menu          — questions about food, drinks, or prices\n"
             "  hours         — questions about opening hours, location, contact or kashrut\n"
             "  general       — anything else\n"
             "If the message only answers the assistant's last question, "
             "return the category of the request in progress.\n"
             "Return ONLY the single category word. No punctuation, no explanation."),
            ("human", "{question}"),
        ])
        self.answer_prompt = ChatPromptTemplate.from_messages([
            ("system",
             "You are a helpful restaurant assistant. Use only the provided context. "
             "If the context does not contain the answer, say you are not sure. "
             "Prices are in ILS. Reply briefly, in the same language as the question. "
             "A dish that is not vegetarian does not necessarily contain meat: "
             "go by its description. "
             "Never promise that a dish is safe for an allergy: tell the user to check "
             "with the restaurant."),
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
        self.action = None        # מה המשתמש מבקש עכשיו, אם יש בקשה פתוחה
        self.data = {}            # הפרטים שנאספו עד עכשיו
        self.asked = ""           # השאלה האחרונה ששאלנו
        self.confirming = False   # האם מחכים ל"כן"
        self.notes_asked = False  # האם כבר שאלנו על בקשה מיוחדת
        self.hours_unverified = False  # לא מצאנו באינטרנט את שעות הפתיחה ליום ההזמנה

    # ---------- ניתוב ----------

    def classify_question(self, question: str):
        """Use the LLM to classify the user's intent."""
        if not self.llm:
            # בלי מפתח: מילות מפתח פשוטות, רק לשאלות על תפריט ושעות
            if any(word in question for word in ("תפריט", "מנה", "מנות", "מחיר", "menu")):
                return "menu"
            if any(word in question for word in ("שעות", "פתוח", "כתובת", "כשר", "hours")):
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

    def answer(self, question: str):
        """Route the message, and return the reply."""
        word = question.strip(" .!?,\n").lower()
        if self.pending_menu_question and not self.action:
            # ההודעה היא התשובה לשאלה "על איזו מסעדה?"
            self.restaurant = question.strip()
            pending, self.pending_menu_question = self.pending_menu_question, None
            return self._answer_from_web(pending, self.pending_category)
        if self.action == "reservation" and self.notes_asked and not self.confirming \
                and word in NO_NOTES:
            return self._handle_reservation()
        if self.action:
            if word in STOP or (self.confirming and word in NO):
                self._reset()
                return "בסדר, לא ביצעתי כלום. במה עוד לעזור?"
            if self.confirming and word in YES:
                return self._execute()

        category = self.classify_question(question)

        if self.action == "reservation" and category == "cancellation":
            self._reset()
            return (
                "עצרתי את ההזמנה החדשה, והיא לא נשמרה. "
                "כדי לבטל הזמנה קיימת, כתוב: תבטל את ההזמנה שלי"
            )
        if self.action and category == "general":
            category = self.action   # תשובה לשאלה ששאלנו
        if self.action == "reservation" and category == "update":
            category = "reservation"  # תיקון של הזמנה שעוד לא נשמרה

        if category in ("menu", "hours"):
            reply = self._answer_from_web(question, category)
            return f"{reply}\n\nנחזור לבקשה שלך: {self.asked}" if self.action else reply

        if category == "general":
            if not self.llm:
                return "המפתח של Gemini לא נטען, ולכן אני לא יכול להזמין, לעדכן או לבטל."
            return (
                "אני יכול להזמין שולחן, לעדכן או לבטל הזמנה, להציג את ההזמנות שלך, "
                "ולענות על שאלות על התפריט ושעות הפתיחה."
            )

        if category != self.action:
            self._reset()
            self.action = category
            if self.phone:
                self.data["phone"] = self.phone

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

    def _ask(self, text: str, confirming: bool = False):
        """Send a question, and remember it until the user answers."""
        self.asked = text
        self.confirming = confirming
        return text

    # ---------- שאלות על התפריט והמסעדה ----------

    def _answer_from_database(self, question: str, category: str):
        """Fetch the relevant rows, and let the LLM phrase the answer."""
        if category == "menu":
            rows = get_menu_items(self.db_path, **self._menu_filters(question))
            context = "\n".join(
                f"- {row['item_name']} ({row['category']}): {row['description']} | "
                f"{row['price']:.0f} ILS | "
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
            )
        if not self.llm:
            return context
        chain = self.answer_prompt | self.llm | StrOutputParser()
        return chain.invoke({"question": question, "context": context})

    def _answer_from_web(self, question: str, category: str):
        """Search the internet for the restaurant's menu or hours, and answer from it."""
        if not self.llm:
            return self._answer_from_backup(question, category)

        found = self._extract(
            question,
            "restaurant (the name of the restaurant the user asks about, "
            "with the city or branch if given)",
        )
        if found.get("restaurant"):
            self.restaurant = str(found["restaurant"])
        if not self.restaurant:
            if self.action:
                # באמצע הזמנה לא עוצרים כדי לשאול על מסעדה
                return self._answer_from_backup(question, category)
            self.pending_menu_question = question
            self.pending_category = category
            return "על איזו מסעדה? אפשר לכתוב שם ועיר, למשל: ג'פניקה מודיעין"

        if category == "menu":
            task = (
                f"Find the current menu of the restaurant: {self.restaurant}.\n"
                "Answer only from what you find online: dishes, descriptions and prices in ILS. "
                "Never invent dishes or prices. If you cannot find the menu, say so. "
                "Prices may have changed, so say where they come from."
            )
        else:
            task = (
                f"Find the current opening hours, address, phone and kashrut of the "
                f"restaurant: {self.restaurant}. Use the official site or Google Maps first.\n"
                "Answer only from what you find online. Never guess hours. "
                "If sources disagree or you cannot find them, say so and suggest calling."
            )
        try:
            reply, sources = self._search_web(
                f"{task}\nToday is {date.today():%A %Y-%m-%d}.\n"
                f"User question: {question}\n"
                "Reply briefly, in the same language as the question."
            )
        except Exception as error:
            print(f"web search failed: {error}")
            return (
                f"לא הצלחתי לחפש באינטרנט מידע על {self.restaurant}. "
                "אפשר לנסות שוב בעוד רגע."
            )
        if sources:
            reply += "\n\nמקורות: " + ", ".join(sources[:3])
        return reply

    def _answer_from_backup(self, question: str, category: str):
        """Answer from the demo data in the database, and say clearly that it is not from the internet."""
        return f"{DB_FALLBACK_NOTE}\n\n{self._answer_from_database(question, category)}"

    def _search_web(self, prompt: str):
        """Ask Gemini with Google Search turned on. Return the answer and the source sites."""
        model = self.search_llm or self.llm
        response = model.bind_tools([{"google_search": {}}]).invoke(prompt)
        metadata = response.response_metadata.get("grounding_metadata") or {}
        sources = []
        for chunk in metadata.get("grounding_chunks") or []:
            title = (chunk.get("web") or {}).get("title")
            if title and title not in sources:
                sources.append(title)
        content = response.content
        if isinstance(content, list):
            # התשובה יכולה להגיע בחלקים: מחברים רק את חלקי הטקסט
            content = "".join(
                part.get("text", "") if isinstance(part, dict) else str(part)
                for part in content
            )
        return content, sources

    def _menu_filters(self, question: str):
        """'מה יש צמחוני עד 50 שקל?' -> {'vegetarian': True, 'max_price': 50.0}."""
        if not self.llm:
            return {}
        found = self._extract(
            question,
            "vegetarian (true only if the user wants vegetarian food), "
            "spicy (true = wants spicy, false = wants not spicy), "
            "max_price (number), "
            "category (one of: ראשונות, עיקריות, קינוחים, שתייה)",
        )
        filters = {}
        if found.get("vegetarian") is True:
            filters["vegetarian"] = True
        if isinstance(found.get("spicy"), bool):
            filters["spicy"] = found["spicy"]
        if found.get("category") in ("ראשונות", "עיקריות", "קינוחים", "שתייה"):
            filters["category"] = found["category"]
        try:
            filters["max_price"] = float(found["max_price"])
        except (KeyError, TypeError, ValueError):
            pass
        return filters

    # ---------- איסוף ובדיקה של פרטים ----------

    def _extract(self, question: str, fields: str, situation: str = ""):
        """Ask the LLM for details as JSON. Return {} if it fails."""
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

    def _collect(self, question: str):
        """Add the details from this message to self.data. Return a problem, or None."""
        found = self._extract(
            question,
            "customer_name, phone, date (YYYY-MM-DD), time (HH:MM, 24-hour), "
            "party_size (integer, total number of guests), "
            "area (inside, outside or bar), "
            "notes (special requests: allergy, birthday, high chair and so on), "
            "reservation_id (integer), "
            "restaurant (the name of the restaurant, only if the user names one)",
            f"Request in progress: {self.action}. Known so far: "
            f"{json.dumps(self.data, ensure_ascii=False)}. "
            f"The assistant asked: {self.asked or 'nothing yet'}\n"
            "For an update, date, time, party_size and area are the NEW values. "
            "reservation_id is only a number the user calls the booking number, "
            "or a bare number given when asked for it.",
        )
        new = {key: value for key, value in found.items() if value not in (None, "")}
        if "restaurant" in new:
            # זוכרים את המסעדה לשאלות על תפריט ושעות. היא לא חלק מההזמנה
            self.restaurant = str(new.pop("restaurant"))
            if self.action == "reservation":
                self.data["restaurant"] = self.restaurant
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
                new["date"] = date.fromisoformat(str(new["date"])).isoformat()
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

    def _opening_hours(self, restaurant: str, day: str):
        """The real opening hours of the restaurant on that day, from the internet.

        Returns {"closed": bool, "ranges": [["12:00", "23:00"], ...]}, or None if not found.
        """
        weekday = date.fromisoformat(day).strftime("%A")
        key = (restaurant, weekday)
        if key in self.hours_cache:
            return self.hours_cache[key]
        hours = None
        try:
            raw, _ = self._search_web(
                f"Find the opening hours of the restaurant {restaurant} on {weekday} {day}. "
                "Use the official site or Google Maps first, and check for holiday hours.\n"
                "Return ONLY a JSON object, no other text:\n"
                '{"found": true or false, "closed": true or false, '
                '"ranges": [["HH:MM", "HH:MM"]]}\n'
                "Use 24-hour times. One pair per opening period that day. "
                'If it closes after midnight, write the closing time as it is, e.g. "01:00". '
                "If you cannot find reliable hours, return found false. Never guess."
            )
            found = json.loads(raw[raw.index("{"): raw.rindex("}") + 1])
            if found.get("found"):
                ranges = [
                    [datetime.strptime(start, "%H:%M").strftime("%H:%M"),
                     datetime.strptime(end, "%H:%M").strftime("%H:%M")]
                    for start, end in found.get("ranges") or []
                ]
                if found.get("closed") or ranges:
                    hours = {"closed": bool(found.get("closed")), "ranges": ranges}
        except Exception as error:
            print(f"opening hours search failed: {error}")
        if hours is not None:
            self.hours_cache[key] = hours   # שומרים רק תשובה שנמצאה, כדי לנסות שוב אחרת
        return hours

    @staticmethod
    def _is_open(ranges: list, time: str) -> bool:
        """Is the time inside one of the opening periods? Handles closing after midnight."""
        for start, end in ranges:
            if start < end and start <= time < end:
                return True
            if end <= start and (time >= start or time < end):
                return True
        return False

    def _check_table(self, booking: dict, ignore_id: int = None):
        """Check the real opening hours and free seats. Return a question to ask, or None if all is well."""
        day, time, guests = booking["date"], booking["time"], booking["party_size"]
        restaurant = booking.get("restaurant") or "המסעדה"

        if guests > MAX_PARTY_SIZE:
            self.data.pop("party_size", None)
            return (
                f"לקבוצה של יותר מ-{MAX_PARTY_SIZE} סועדים צריך להתקשר ישירות ל{restaurant}. "
                "להמשיך עם מספר קטן יותר?"
            )

        name = DAYS[date.fromisoformat(day).weekday()]
        hours = self._opening_hours(restaurant, day) if booking.get("restaurant") else None
        self.hours_unverified = hours is None
        if hours and hours["closed"]:
            self.data.pop("date", None)
            return f"ביום {name} {restaurant} סגורה. איזה יום אחר מתאים?"
        if hours and not self._is_open(hours["ranges"], time):
            self.data.pop("time", None)
            periods = " ו-".join(f"{start}-{end}" for start, end in hours["ranges"])
            return f"ביום {name} {restaurant} פתוחה בשעות {periods}. איזו שעה מתאימה?"
        wanted = datetime.fromisoformat(f"{day} {time}")
        if wanted < datetime.now():
            self.data.pop("time", None)
            return "השעה הזו כבר עברה. איזו שעה מתאימה?"

        free = get_free_seats(self.db_path, day, time, ignore_id, booking.get("restaurant"))
        fitting = [area for area in AREAS if free[area] >= guests]
        area = booking.get("area")
        if area in fitting:
            return None

        if fitting:
            options = ", ".join(f"{AREAS[a][0]} ({free[a]} מקומות)" for a in fitting)
            start = f"{AREAS[area][0]} אין מספיק מקום בשעה {time}. " if area else ""
            self.data.pop("area", None)
            return f"{start}איפה תרצה לשבת? פנוי: {options}"

        others = []
        for minutes in (-30, 30, -60, 60, -90, 90, -120, 120):
            other = wanted + timedelta(minutes=minutes)
            other_time = other.strftime("%H:%M")
            if (other.date() == wanted.date() and other >= datetime.now()
                    and (not hours or self._is_open(hours["ranges"], other_time))
                    and max(get_free_seats(self.db_path, day, other_time, ignore_id,
                                           booking.get("restaurant")).values())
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
        """Find the user's booking by phone. Return the booking, or a question to ask."""
        number = str(self.data.get("reservation_id", ""))
        if number:
            # להזמנות מהגרסה הישנה אין טלפון, ולכן אפשר להגיע אליהן לפי מספר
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
        self.phone = self.data["phone"]
        if number:
            for booking in bookings:
                if str(booking["id"]) == number:
                    return booking
            del self.data["reservation_id"]
            start = f"לא מצאתי אצלך הזמנה פעילה מספר {number}. "
        elif len(bookings) == 1:
            return bookings[0]
        else:
            start = ""
        lines = "\n".join(self._describe(booking) for booking in bookings)
        return f"{start}מה מספר ההזמנה?\n{lines}"

    def _describe(self, booking: dict) -> str:
        """One readable line about a booking."""
        parts = [
            booking["customer_name"],
            *([booking["restaurant"]] if booking.get("restaurant") else []),
            f"{show_date(booking['date'])} בשעה {booking['time']}",
            f"{booking['party_size']} סועדים",
            AREAS[booking["area"]][0],
        ]
        if booking.get("notes"):
            parts.append(f"בקשה: {booking['notes']}")
        start = f"הזמנה {booking['id']}: " if booking.get("id") else ""
        return start + ", ".join(parts)

    # ---------- הטיפול בכל בקשה ----------

    def _handle_reservation(self):
        """Collect the missing details, check the table, and ask for confirmation."""
        if not self.data.get("restaurant") and self.restaurant:
            # המסעדה שהמשתמש כבר שאל עליה בשיחה
            self.data["restaurant"] = self.restaurant
        required = {
            "restaurant": "באיזו מסעדה",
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
            if other["date"] == self.data["date"]:
                warning = f"\nשים לב: כבר יש לך הזמנה באותו יום, מספר {other['id']}."
                break
        if not self.data.get("notes") and not self.notes_asked:
            # שואלים על בקשה מיוחדת לפני האישור, כשאלה נפרדת
            self.notes_asked = True
            return self._ask(
                "יש בקשה מיוחדת? למשל אלרגיה, יום הולדת או כיסא לתינוק. "
                "אם אין, כתוב: אין"
            )
        return self._ask(
            f"לאשר? {self._describe({**self.data, 'id': None})}, "
            f"טלפון: {self.data['phone']}{warning}{self._hours_warning()}\n"
            "כתוב כן כדי לאשר, או לא כדי לבטל.",
            confirming=True,
        )

    def _hours_warning(self):
        """A warning line when the real opening hours could not be checked."""
        if not self.hours_unverified:
            return ""
        return (
            "\nשים לב: לא מצאתי באינטרנט את שעות הפתיחה ליום הזה, "
            "ולכן לא יכולתי לוודא שהמסעדה פתוחה. כדאי לוודא בטלפון."
        )

    def _handle_update(self):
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
            f"לעדכן?\nהיום: {self._describe(booking)}\n"
            f"אחרי: {self._describe({**booking, **changes})}{self._hours_warning()}",
            confirming=True,
        )

    def _changes(self, booking: dict):
        """The details the user gave that differ from the booking."""
        keys = ("party_size", "date", "time", "area", "notes")
        return {k: self.data[k] for k in keys if self.data.get(k) not in (None, booking[k])}

    def _handle_cancellation(self):
        """Find the booking, and ask for confirmation."""
        booking = self._find_booking()
        if isinstance(booking, str):
            return self._ask(booking)
        self.data["reservation_id"] = booking["id"]
        return self._ask(f"לבטל? {self._describe(booking)}", confirming=True)

    def _handle_my_bookings(self):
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

    def _execute(self):
        """The user said yes: check once more, save, and notify n8n."""
        action, data = self.action, self.data

        if action == "reservation":
            # בודקים שוב, כי אולי מישהו אחר תפס את המקום בינתיים
            problem = self._check_table(data)
            if problem:
                return self._ask(problem)
            booking = {key: data[key] for key in
                       ("customer_name", "date", "time", "party_size", "area")}
            booking.update(contact=data["phone"], notes=data.get("notes"),
                           restaurant=data.get("restaurant"))
            booking["id"] = book_reservation(self.db_path, **booking)
            self.phone = data["phone"]
            self._notify_n8n(booking, "reservation")
            self._reset()
            return f"ההזמנה נשמרה! {self._describe(booking)}"

        booking = next((b for b in get_reservations(self.db_path)
                        if b["id"] == data["reservation_id"]), None)
        if not booking:
            self._reset()
            return "ההזמנה הזו כבר לא פעילה."

        if action == "update":
            changes = self._changes(booking)
            problem = self._check_table({**booking, **changes}, ignore_id=booking["id"])
            if problem:
                return self._ask(problem)
            update_reservation(self.db_path, booking["id"], **changes)
            self._reset()
            return f"ההזמנה עודכנה! {self._describe({**booking, **changes})}"

        cancel_reservation(self.db_path, booking["id"])
        keys = ("id", "restaurant", "customer_name", "date", "time", "party_size",
                "contact", "area", "notes")
        self._notify_n8n({key: booking[key] for key in keys}, "cancellation")
        self._reset()
        return f"הזמנה מספר {booking['id']} בוטלה."

    # ---------- שליחה ל-n8n ----------

    def _notify_n8n(self, data: dict, event: str):
        """POST the event to n8n. A failure here must not break the chatbot."""
        url = os.getenv("N8N_WEBHOOK_URL")
        if not url:
            return
        try:
            request = urllib.request.Request(
                url,
                data=json.dumps({**data, "event": event}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            urllib.request.urlopen(request, timeout=5).close()
        except Exception as error:
            print(f"n8n notification failed: {error}")


# ---------- תזכורות ----------
def send_reminders(db_path: str, sender: "RestaurantChatbot"):
    """Send a reminder to n8n for every booking whose reminder time has come."""
    for booking in get_reminders(db_path):
        keys = ("id", "restaurant", "customer_name", "date", "time", "party_size",
                "contact", "area", "notes")
        sender._notify_n8n({key: booking[key] for key in keys}, "reminder")
        mark_reminder_sent(db_path, booking["id"])


def reminder_loop(db_path: str):
    """Check for due reminders once a minute, in the background."""
    sender = RestaurantChatbot(db_path)
    while True:
        try:
            send_reminders(db_path, sender)
        except Exception as error:
            print(f"reminder check failed: {error}")
        time.sleep(60)

# ---------- הרצה בטרמינל ----------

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
