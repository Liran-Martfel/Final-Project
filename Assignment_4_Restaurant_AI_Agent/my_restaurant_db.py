"""SQLite setup and query helpers for the restaurant chatbot.

The database is the restaurant's own booking system: its menu, details,
opening hours and reservations all live in one SQLite file.
"""

import sqlite3
from datetime import datetime, timedelta
from typing import Any, Dict, List, Tuple

# Seating areas: key -> (Hebrew name shown to customers, number of seats).
AREAS = {
    "inside": ("בפנים", 40),
    "outside": ("בחוץ", 20),
    "bar": ("בבר", 10),
}

# Raise this number after changing MENU_ROWS, DETAILS_ROW or HOURS_ROWS:
# the next start replaces the restaurant data, and keeps the reservations.
DEMO_DATA_VERSION = 3

MENU_ROWS = [
    # ראשונות
    ("פטריות מוקפצות", "ראשונות", "פורטובלו ושמפניון במחבת עם שום, עשבי תיבול ויין לבן", 48, 1, 0, 1),
    ("קרפצ'יו סינטה", "ראשונות", "120 גרם, שמן זית, בלסמי מצומצם ופלפל גרוס", 58, 0, 0, 1),
    ("טרטר בקר", "ראשונות", "140 גרם, צלפים, שאלוט, חרדל וטוסטים", 64, 0, 1, 1),
    ("אסאדו מפורק על בריוש", "ראשונות", "150 גרם, איולי שום קונפי ובצל מקורמל", 62, 0, 0, 1),
    ("כרובית צלויה", "ראשונות", "כרובית שלמה מהתנור עם טחינה וסומאק", 48, 1, 0, 1),
    ("חציל בלאדי שרוף", "ראשונות", "טחינה, סילאן, עגבניות מגורדות וצנוברים", 46, 1, 0, 1),
    ("סיגרים מרוקאיים", "ראשונות", "3 יחידות (180 גרם), בשר בקר מתובל וטחינה", 52, 0, 1, 1),
    ("מאפה בשר מהטאבון", "ראשונות", "בצק פריך במילוי בשר טחון, בצל ובהרט", 54, 0, 0, 1),
    ("כבד עוף צרוב", "ראשונות", "160 גרם, ריבת בצל וצנימים", 50, 0, 0, 1),

    # בשרים - קטגוריה רגילה (מינימום 250 גרם לפני צלייה, ללא עצם)
    ("אסאדו במעשנה", "בשרים", "350 גרם ללא עצם לפני צלייה, בישול איטי 12 שעות", 136, 0, 0, 1),
    ("קבב הבית", "בשרים", "280 גרם לפני צלייה, בקר וטלה, בצל, פטרוזיליה וטחינה", 94, 0, 1, 1),
    ("המבורגר פרימיום", "בשרים", "250 גרם לפני צלייה, בלנד בקר וצ'יפס שום", 86, 0, 0, 1),
    ("שיפודי פרגית", "בשרים", "300 גרם ללא עצם לפני צלייה, כורכום, כמון וחריסה", 89, 0, 1, 1),
    ("שניצל וינאי עגל", "בשרים", "260 גרם ללא עצם לפני צלייה, ציפוי פריך, לימון וסלט תפו\"א", 104, 0, 0, 1),

    # בשרים פרימיום
    ("פילה בקר", "בשרים פרימיום", "250 גרם ללא עצם לפני צלייה, חמאת שום או דמי גלאס", 189, 0, 0, 1),
    ("אנטריקוט מיושן", "בשרים פרימיום", "300 גרם ללא עצם לפני צלייה, יישון 28 יום ורוטב יין אדום", 174, 0, 0, 1),
    ("סינטה", "בשרים פרימיום", "300 גרם ללא עצם לפני צלייה, שום צלוי ורוזמרין", 158, 0, 0, 1),
    ("וואגיו A5", "בשרים פרימיום", "180 גרם ללא עצם, צריבה מהירה במלח ים", 340, 0, 0, 1),
    ("וואגיו A3", "בשרים פרימיום", "240 גרם ללא עצם, איזון שיוש וטעם בשרי עמוק", 245, 0, 0, 1),

    # קינוחים
    ("טרמיסו", "קינוחים", "בישקוטים באספרסו, קרם מסקרפונה ואבקת קקאו", 48, 1, 0, 1),
    ("קרם ברולה", "קינוחים", "קרם וניל אפוי עם שכבת סוכר מקורמלת", 44, 1, 0, 1),
    ("סאנדיי", "קינוחים", "גלידת וניל, סירופ שוקולד חם, אגוזים וקצפת", 46, 1, 0, 1),
    ("גלידה", "קינוחים", "3 כדורים בטעמים מתחלפים", 36, 1, 0, 1),
    ("סורבה", "קינוחים", "3 כדורים פירותיים מרעננים", 36, 1, 0, 1),
    ("קרמינו שוקולד מריר", "קינוחים", "קרם שוקולד מריר 70%, מלח ים ושמן זית", 48, 1, 0, 1),
    ("סופלה שוקולד", "קינוחים", "עוגה חמה עם מרכז נוזלי וכדור גלידה בצד", 49, 1, 0, 1),

    # שתייה (ללא אלכוהול / חם)
    ("לימונדה נענע", "שתייה", "סחיטה טרייה, נענע וקרח גרוס", 22, 1, 0, 1),
    ("סודה / מים מינרליים", "שתייה", "בקבוק זכוכית 750 מ\"ל", 24, 1, 0, 1),
    ("קולה / קולה זירו", "שתייה", "בקבוק זכוכית 330 מ\"ל", 18, 1, 0, 1),
    ("אספרסו כפול / הפוך", "שתייה", "קפה קלייה כהה, חלב רגיל או סויה", 18, 1, 0, 1),

    # אלכוהול
    ("קברנה סוביניון הבית", "אלכוהול", "כוס יין אדום יבש (150 מ\"ל)", 46, 1, 0, 1),
    ("מלבק רזרב", "אלכוהול", "כוס יין אדום מלא גוף לבשרים (150 מ\"ל)", 58, 1, 0, 1),
    ("בירה מהחבית", "אלכוהול", "חצי ליטר לאגר או IPA", 36, 1, 0, 1),
    ("וויסקי סינגל מאלט", "אלכוהול", "מנה 50 מ\"ל, נקי או עם קרח", 68, 1, 0, 1),
    ("ג'ין טוניק", "אלכוהול", "ג'ין, טוניק, ליים ורוזמרין", 52, 1, 0, 1),
    ("נגרוני", "אלכוהול", "ג'ין, קמפרי וורמוט אדום", 54, 1, 0, 1),

    # ילדים
    ("סטייק ילדים", "ילדים", "עד 100 גרם בקר צרוב על הגריל עם צ'יפס", 64, 0, 0, 1),
    ("המבורגר ילדים", "ילדים", "150 גרם בקר בלחמנייה עם צ'יפס", 56, 0, 0, 1),
    ("שניצלונים", "ילדים", "180 גרם חזה עוף פריך עם פירה", 52, 0, 0, 1),
    ("קבב ילדים", "ילדים", "160 גרם בקר על שיפוד עם אורז או צ'יפס", 54, 0, 0, 1),
    ("פרגיות ילדים", "ילדים", "150 גרם פרגית על הגריל עם תוספת לבחירה", 58, 0, 0, 1),
    ("נקניקיות ילדים", "ילדים", "2 יחידות (140 גרם) בגריל עם צ'יפס", 48, 0, 0, 1),
]

# Drink categories: left out of food questions such as "what is vegetarian?".
DRINK_CATEGORIES = ("שתייה", "אלכוהול")

DETAILS_ROW = (
    "Eat meat", "רחוב מרטי 12, תל אביב", "03-535335",
    "hello@eatmeat.co.il", "Eatmeat.co.il", "בשרית",
)

HOURS_ROWS = [
    ("שני", "17:00", "22:00", ""),
    ("שלישי", "17:00", "22:00", ""),
    ("רביעי", "17:00", "22:00", ""),
    ("חמישי", "17:00", "23:30", ""),
    ("שישי", "18:00", "02:00", "עד אחרון הלקוחות"),
    ("שבת", "19:30", "23:30", "פתוח רק בערב"),
    ("ראשון", "17:00", "22:00", ""),
]
# Hebrew day names, Monday first, so DAYS[date.weekday()] is the day's name.
DAYS = [row[0] for row in HOURS_ROWS]

# Reminders are sent REMINDER_HOURS before the booking. A booking made later than
# that gets its reminder LATE_BOOKING_DELAY_MINUTES after it was made.
REMINDER_HOURS = 3
LATE_BOOKING_DELAY_MINUTES = 15
TIME_FORMAT = "%Y-%m-%d %H:%M:%S"


def initialize_database(db_path: str = "my_restaurant.sqlite") -> None:
    """Create the tables, upgrade an older file, and fill in the restaurant data.

    Safe to call on every start: existing reservations are never deleted.

    Args:
        db_path: Path to the SQLite file. It is created if it does not exist.
    """
    with sqlite3.connect(db_path) as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version < DEMO_DATA_VERSION:
            # Replace only the restaurant data. The reservations table is kept.
            for table in ("menu_items", "restaurant_details", "opening_hours"):
                conn.execute(f"DROP TABLE IF EXISTS {table}")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS menu_items (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                item_name     TEXT NOT NULL,
                category      TEXT NOT NULL,
                description   TEXT NOT NULL,
                price         REAL NOT NULL,
                is_vegetarian INTEGER NOT NULL DEFAULT 0,
                is_spicy      INTEGER NOT NULL DEFAULT 0,
                is_available  INTEGER NOT NULL DEFAULT 1
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS restaurant_details (
                id      INTEGER PRIMARY KEY CHECK (id = 1),
                name    TEXT NOT NULL,
                address TEXT NOT NULL,
                phone   TEXT NOT NULL,
                email   TEXT NOT NULL,
                website TEXT NOT NULL,
                kosher  TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS opening_hours (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                day_of_week TEXT NOT NULL UNIQUE,
                open_time   TEXT NOT NULL,
                close_time  TEXT NOT NULL,
                notes       TEXT
            )
            """
        )
        # The reservations table from the assignment, plus a seating area and special requests.
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS reservations (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                customer_name TEXT NOT NULL,
                date          TEXT NOT NULL,
                time          TEXT NOT NULL,
                party_size    INTEGER NOT NULL,
                contact       TEXT,
                status        TEXT NOT NULL DEFAULT 'confirmed',
                created_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                area          TEXT NOT NULL DEFAULT 'inside',
                notes         TEXT
            )
            """
        )
        # A file from an older version: add the missing columns without losing reservations.
        columns = {row[1] for row in conn.execute("PRAGMA table_info(reservations)")}
        if "area" not in columns:
            conn.execute(
                "ALTER TABLE reservations ADD COLUMN area TEXT NOT NULL DEFAULT 'inside'"
            )
        if "notes" not in columns:
            conn.execute("ALTER TABLE reservations ADD COLUMN notes TEXT")

        if "reminder_sent" not in columns:
            conn.execute("ALTER TABLE reservations ADD COLUMN reminder_sent INTEGER NOT NULL DEFAULT 0")
        if "email" not in columns:
            # The customer's email, for confirmations sent by n8n.
            conn.execute("ALTER TABLE reservations ADD COLUMN email TEXT")
        if "restaurant" not in columns:
            # The restaurant name, sent to n8n for the customer messages.
            conn.execute("ALTER TABLE reservations ADD COLUMN restaurant TEXT")
        if "remind_at" not in columns:
            # When to send the reminder, in local time.
            conn.execute("ALTER TABLE reservations ADD COLUMN remind_at TEXT")
        if "telegram_chat_id" not in columns:
            # The customer's Telegram chat, so n8n can message them. Set only for Telegram bookings.
            conn.execute("ALTER TABLE reservations ADD COLUMN telegram_chat_id TEXT")
        if "attendance" not in columns:
            # Marked by the owner: 'arrived' or 'no_show'. NULL until someone marks it.
            conn.execute("ALTER TABLE reservations ADD COLUMN attendance TEXT")
        if "arrived_guests" not in columns:
            # How many people actually came, when it differs from party_size.
            conn.execute("ALTER TABLE reservations ADD COLUMN arrived_guests INTEGER")
        # Every booking, update and cancellation, with its local time, for the owner's summaries.
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS booking_events (
                id             INTEGER PRIMARY KEY AUTOINCREMENT,
                reservation_id INTEGER NOT NULL,
                event          TEXT NOT NULL,
                happened_at    TEXT NOT NULL,
                description    TEXT NOT NULL
            )
            """
        )
        # The summaries already sent, so each one is sent once, even by two programs.
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS summaries_sent (
                kind       TEXT NOT NULL,
                period_end TEXT NOT NULL,
                PRIMARY KEY (kind, period_end)
            )
            """
        )
        _seed_if_empty(conn)
        conn.execute(f"PRAGMA user_version = {DEMO_DATA_VERSION}")


def _seed_if_empty(conn: sqlite3.Connection) -> None:
    """Insert the restaurant data, only into tables that are still empty.

    Args:
        conn: An open connection to the database.
    """
    if conn.execute("SELECT COUNT(*) FROM menu_items").fetchone()[0] == 0:
        conn.executemany(
            "INSERT INTO menu_items (item_name, category, description, price,"
            " is_vegetarian, is_spicy, is_available) VALUES (?, ?, ?, ?, ?, ?, ?)",
            MENU_ROWS,
        )
    if conn.execute("SELECT COUNT(*) FROM restaurant_details").fetchone()[0] == 0:
        conn.execute(
            "INSERT INTO restaurant_details (id, name, address, phone, email, website, kosher)"
            " VALUES (1, ?, ?, ?, ?, ?, ?)",
            DETAILS_ROW,
        )
    if conn.execute("SELECT COUNT(*) FROM opening_hours").fetchone()[0] == 0:
        conn.executemany(
            "INSERT INTO opening_hours (day_of_week, open_time, close_time, notes)"
            " VALUES (?, ?, ?, ?)",
            HOURS_ROWS,
        )


# ---------- Menu and restaurant details ----------

def get_menu_items(
    db_path: str, vegetarian: bool = False, spicy: bool = None,
    max_price: float = None, category: str = None, food_only: bool = False
) -> List[Dict[str, Any]]:
    """Return the available dishes, optionally filtered.

    Args:
        db_path: Path to the SQLite file.
        vegetarian: Only vegetarian dishes.
        spicy: True for spicy dishes only, False for non-spicy only, None for both.
        max_price: Highest price in ILS.
        category: A menu category, e.g. "קינוחים".
        food_only: Leave out the drink categories.

    Returns:
        One dict per dish, in menu order.
    """
    sql = "SELECT * FROM menu_items WHERE is_available = 1"
    params: List[Any] = []
    if vegetarian:
        sql += " AND is_vegetarian = 1"
    if spicy is not None:
        sql += " AND is_spicy = ?"
        params.append(int(spicy))
    if max_price is not None:
        sql += " AND price <= ?"
        params.append(max_price)
    if category:
        sql += " AND category = ?"
        params.append(category)
    if food_only:
        sql += f" AND category NOT IN ({', '.join('?' * len(DRINK_CATEGORIES))})"
        params.extend(DRINK_CATEGORIES)
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(row) for row in conn.execute(sql + " ORDER BY id", params)]


def get_menu_categories(db_path: str) -> List[str]:
    """Return the menu categories, in menu order.

    Args:
        db_path: Path to the SQLite file.

    Returns:
        Category names, e.g. ["ראשונות", "בשרים", "קינוחים"].
    """
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute(
            "SELECT category FROM menu_items GROUP BY category ORDER BY MIN(id)"
        ).fetchall()
    return [row[0] for row in rows]


def get_restaurant_details_and_hours(
    db_path: str
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Return the restaurant details and its opening hours.

    Args:
        db_path: Path to the SQLite file.

    Returns:
        A (details, hours) pair: the details row as a dict, and one dict per day.
    """
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        details = conn.execute("SELECT * FROM restaurant_details WHERE id = 1").fetchone()
        hours = conn.execute("SELECT * FROM opening_hours ORDER BY id").fetchall()
        return (dict(details) if details else {}), [dict(row) for row in hours]


# ---------- Reservations ----------

def book_reservation(
    db_path: str, customer_name: str, date: str,
    time: str, party_size: int, contact: str = None,
    area: str = "inside", notes: str = None, restaurant: str = None, email: str = None,
    telegram_chat_id: str = None
) -> int:
    """Insert a new reservation and schedule its reminder.

    Args:
        db_path: Path to the SQLite file.
        customer_name: Name for the booking.
        date: The day, as YYYY-MM-DD.
        time: The time, as HH:MM.
        party_size: Number of guests.
        contact: The customer's phone number, used to find the booking later.
        area: A key of AREAS.
        notes: Special requests.
        restaurant: The restaurant name, sent to n8n.
        email: Where n8n sends the confirmation.
        telegram_chat_id: The customer's Telegram chat, for messages from n8n.

    Returns:
        The new reservation ID.
    """
    remind_at = reminder_time(date, time)
    with sqlite3.connect(db_path) as conn:
        cursor = conn.execute(
            "INSERT INTO reservations"
            " (customer_name, date, time, party_size, contact, area, notes, remind_at,"
            " restaurant, email, telegram_chat_id)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (customer_name, date, time, party_size, contact, area, notes, remind_at,
             restaurant, email, telegram_chat_id)
        )
        return cursor.lastrowid


def update_reservation(
    db_path: str, reservation_id: int,
    party_size: int = None, date: str = None, time: str = None,
    area: str = None, notes: str = None
) -> bool:
    """Change only the given details of a confirmed booking.

    A new date or time also reschedules the reminder.

    Args:
        db_path: Path to the SQLite file.
        reservation_id: The booking to change.
        party_size: New number of guests, or None to keep it.
        date: New day, or None to keep it.
        time: New time, or None to keep it.
        area: New seating area, or None to keep it.
        notes: New special requests, or None to keep them.

    Returns:
        False if no confirmed booking has this ID.
    """
    with sqlite3.connect(db_path) as conn:
        # COALESCE(?, date) means: use the new value, or keep the old one if it is None.
        cursor = conn.execute(
            "UPDATE reservations SET"
            " party_size = COALESCE(?, party_size),"
            " date = COALESCE(?, date),"
            " time = COALESCE(?, time),"
            " area = COALESCE(?, area),"
            " notes = COALESCE(?, notes)"
            " WHERE id = ? AND status = 'confirmed'",
            (party_size, date, time, area, notes, reservation_id)
        )
        if cursor.rowcount == 0:
            return False
        if date or time:
            # The day or time changed: schedule a new reminder, even if the old one was sent.
            new_date, new_time = conn.execute(
                "SELECT date, time FROM reservations WHERE id = ?", (reservation_id,)
            ).fetchone()
            conn.execute(
                "UPDATE reservations SET remind_at = ?, reminder_sent = 0 WHERE id = ?",
                (reminder_time(new_date, new_time), reservation_id)
            )
        return True


def set_telegram_chat(db_path: str, reservation_id: int, chat_id: str) -> None:
    """Connect a booking to the customer's Telegram chat, for messages from n8n."""
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE reservations SET telegram_chat_id = ? WHERE id = ?",
            (chat_id, reservation_id)
        )


def cancel_reservation(db_path: str, reservation_id: int) -> None:
    """Mark a reservation as canceled (soft delete)."""
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE reservations SET status = 'cancelled' WHERE id = ?",
            (reservation_id,)
        )


def get_reservations(db_path: str, customer_name: str = None) -> list:
    """Return confirmed reservations, optionally filtered by customer name."""
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        if customer_name:
            rows = conn.execute(
                "SELECT * FROM reservations WHERE status='confirmed'"
                " AND customer_name LIKE ?", (f"%{customer_name}%",)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM reservations WHERE status='confirmed'"
            ).fetchall()
        return [dict(r) for r in rows]


def get_reservations_by_date(db_path: str, date: str) -> list:
    """Return all confirmed reservations for one day, ordered by time."""
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM reservations"
            " WHERE status = 'confirmed' AND date = ? ORDER BY time", (date,)
        ).fetchall()
        return [dict(r) for r in rows]


def get_reservations_by_phone(db_path: str, phone: str, from_date: str) -> list:
    """Return the confirmed reservations of one phone number, from a date onwards."""
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM reservations"
            " WHERE status = 'confirmed' AND contact = ? AND date >= ?"
            " ORDER BY date, time", (phone, from_date)
        ).fetchall()
        return [dict(r) for r in rows]


def get_free_seats(
    db_path: str, date: str, time: str, ignore_id: int = None
) -> Dict[str, int]:
    """Return the free seats per area at one date and time.

    Args:
        db_path: Path to the SQLite file.
        date: The day, as YYYY-MM-DD.
        time: The time, as HH:MM.
        ignore_id: A booking to leave out, so an update does not count its own seats.

    Returns:
        Free seats per area, e.g. {'inside': 38, 'outside': 20, 'bar': 10}.
    """
    free = {area: capacity for area, (_, capacity) in AREAS.items()}
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute(
            "SELECT area, SUM(party_size) FROM reservations"
            " WHERE status = 'confirmed' AND date = ? AND time = ? AND id != ?"
            " GROUP BY area",
            (date, time, ignore_id or 0)
        ).fetchall()
    for area, taken in rows:
        free[area] = max(0, free[area] - taken)
    return free


def reminder_time(date: str, time: str, now: datetime = None) -> str:
    """Return when to send the reminder for a booking.

    Normally REMINDER_HOURS before the booking. If that time has already passed,
    LATE_BOOKING_DELAY_MINUTES from now.

    Args:
        date: The booking day, as YYYY-MM-DD.
        time: The booking time, as HH:MM.
        now: The current time. Tests pass a fixed value.

    Returns:
        The reminder time, formatted with TIME_FORMAT.
    """
    now = now or datetime.now()
    start = datetime.fromisoformat(f"{date} {time}")
    remind = start - timedelta(hours=REMINDER_HOURS)
    if remind < now:
        remind = now + timedelta(minutes=LATE_BOOKING_DELAY_MINUTES)
    return remind.strftime(TIME_FORMAT)


def get_reminders(db_path: str, now: datetime = None) -> list:
    """Return the bookings whose reminder is due.

    Args:
        db_path: Path to the SQLite file.
        now: The current time. Tests pass a fixed value.

    Returns:
        Confirmed bookings whose reminder time has come, that were not reminded yet,
        and that have not started.
    """
    now = (now or datetime.now()).strftime(TIME_FORMAT)
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        # Older bookings have no remind_at, so use 3 hours before the booking.
        rows = conn.execute(
            "SELECT * FROM reservations"
            " WHERE status = 'confirmed' AND reminder_sent = 0"
            " AND COALESCE(remind_at, datetime(date || ' ' || time, '-3 hours')) <= ?"
            " AND datetime(date || ' ' || time) > ?",
            (now, now)
        ).fetchall()
        return [dict(r) for r in rows]


def mark_reminder_sent(db_path: str, reservation_id: int) -> bool:
    """Mark a booking's reminder as sent, so it is not sent twice.

    When Gradio and the Telegram bot run together, only the program that marks
    the reminder first gets True, and only it sends the reminder.

    Args:
        db_path: Path to the SQLite file.
        reservation_id: The booking.

    Returns:
        True if this call marked it, False if it was already marked.
    """
    with sqlite3.connect(db_path) as conn:
        cursor = conn.execute(
            "UPDATE reservations SET reminder_sent = 1 WHERE id = ? AND reminder_sent = 0",
            (reservation_id,)
        )
        return cursor.rowcount == 1


# ---------- Activity log and owner summaries ----------

def log_event(db_path: str, reservation_id: int, event: str, description: str,
              at: datetime = None) -> None:
    """Record a booking, update or cancellation for the owner's summaries.

    Args:
        db_path: Path to the SQLite file.
        reservation_id: The booking.
        event: "reservation", "update" or "cancellation".
        description: One line about what happened, in Hebrew.
        at: When it happened. Defaults to now; tests pass a fixed value.
    """
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "INSERT INTO booking_events (reservation_id, event, happened_at, description)"
            " VALUES (?, ?, ?, ?)",
            (reservation_id, event, (at or datetime.now()).strftime(TIME_FORMAT), description),
        )


def get_events(db_path: str, start: datetime, end: datetime) -> List[Dict[str, Any]]:
    """Return the activity after start and up to end, oldest first.

    Args:
        db_path: Path to the SQLite file.
        start: The start of the period, not included.
        end: The end of the period, included.

    Returns:
        One dict per event, with reservation_id, event, happened_at and description.
    """
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM booking_events WHERE happened_at > ? AND happened_at <= ? ORDER BY id",
            (start.strftime(TIME_FORMAT), end.strftime(TIME_FORMAT)),
        ).fetchall()
    return [dict(row) for row in rows]


def claim_summary(db_path: str, kind: str, period_end: datetime) -> bool:
    """Mark a summary as sent, so it is sent only once.

    Args:
        db_path: Path to the SQLite file.
        kind: "daily" or "weekly".
        period_end: The end of the summary's period.

    Returns:
        True if this call claimed it, False if it was already sent.
    """
    with sqlite3.connect(db_path) as conn:
        cursor = conn.execute(
            "INSERT OR IGNORE INTO summaries_sent (kind, period_end) VALUES (?, ?)",
            (kind, period_end.strftime(TIME_FORMAT)),
        )
        return cursor.rowcount == 1


ATTENDANCE = ("arrived", "no_show")
PERIOD_FORMAT = "%Y-%m-%d %H:%M"


def set_attendance(db_path: str, reservation_id: int, attendance: str | None,
                   arrived_guests: int = None) -> dict | None:
    """Mark whether the customers of a confirmed booking arrived.

    Args:
        db_path: Path to the SQLite file.
        reservation_id: The booking.
        attendance: "arrived", "no_show", or None to remove the mark.
        arrived_guests: With "arrived": how many people came, when not all of the booking.

    Returns:
        The booking, or None if no confirmed booking has this ID.
    """
    if attendance is not None and attendance not in ATTENDANCE:
        raise ValueError(f"attendance must be one of {ATTENDANCE}")
    if attendance != "arrived":
        arrived_guests = None
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.execute(
            "UPDATE reservations SET attendance = ?, arrived_guests = ?"
            " WHERE id = ? AND status = 'confirmed'",
            (attendance, arrived_guests, reservation_id),
        )
        if cursor.rowcount != 1:
            return None
        return dict(conn.execute("SELECT * FROM reservations WHERE id = ?",
                                 (reservation_id,)).fetchone())


def get_bookings_between(db_path: str, start: datetime, end: datetime) -> List[Dict[str, Any]]:
    """Return every booking, cancelled ones too, whose time is after start and up to end.

    A cancelled booking also gets cancelled_at, from the activity log, or None if it
    was cancelled before the log existed.

    Args:
        db_path: Path to the SQLite file.
        start: Not included.
        end: Included.

    Returns:
        One dict per booking, ordered by date and time.
    """
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT r.*, (SELECT MAX(e.happened_at) FROM booking_events e"
            "             WHERE e.reservation_id = r.id AND e.event = 'cancellation')"
            "        AS cancelled_at"
            " FROM reservations r"
            " WHERE r.date || ' ' || r.time > ? AND r.date || ' ' || r.time <= ?"
            " ORDER BY r.date, r.time",
            (start.strftime(PERIOD_FORMAT), end.strftime(PERIOD_FORMAT)),
        ).fetchall()
    return [dict(row) for row in rows]


def get_reservation(db_path: str, reservation_id: int) -> dict | None:
    """Return one confirmed booking, or None."""
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM reservations WHERE id = ? AND status = 'confirmed'",
                           (reservation_id,)).fetchone()
    return dict(row) if row else None
