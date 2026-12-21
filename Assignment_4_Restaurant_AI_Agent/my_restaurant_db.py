"""SQLite setup and query helpers for the restaurant chatbot."""

import sqlite3
from datetime import datetime, timedelta
from typing import Any, Dict, List, Tuple

AREAS = {
    "inside": ("בפנים", 40),
    "outside": ("בחוץ", 20),
    "bar": ("בבר", 10),
}

DEMO_DATA_VERSION = 2

MENU_ROWS = [
    ("חומוס הבית", "ראשונות", "חומוס חם עם טחינה, שמן זית ופיתה", 34, 1, 0, 1),
    ("סלט ירוק", "ראשונות", "עלים טריים, מלפפון, שקדים ולימון", 42, 1, 0, 1),
    ("כרובית צלויה", "ראשונות", "כרובית שלמה מהתנור עם טחינה", 46, 1, 0, 1),
    ("סיגרים מרוקאיים", "ראשונות", "בצק פריך במילוי בשר בקר", 48, 0, 0, 1),
    ("פסטה ערביאטה", "עיקריות", "רוטב עגבניות, שום וצ'ילי", 58, 1, 1, 1),
    ("קארי ירקות", "עיקריות", "ירקות בחלב קוקוס עם אורז", 62, 1, 1, 1),
    ("המבורגר", "עיקריות", "220 גרם בקר עם צ'יפס", 74, 0, 0, 1),
    ("שניצל", "עיקריות", "חזה עוף פריך עם פירה בשמן זית", 68, 0, 0, 1),
    ("דג בתנור", "עיקריות", "פילה דניס עם ירקות שורש", 96, 0, 0, 1),
    ("שיפודי פרגית", "עיקריות", "פרגיות על הגריל עם חריסה", 82, 0, 1, 1),
    ("עוגת שוקולד", "קינוחים", "עוגה חמה עם סורבה, ללא חלב", 42, 1, 0, 1),
    ("סורבה פירות", "קינוחים", "שלושה כדורים בטעמים מתחלפים", 32, 1, 0, 1),
    ("לימונדה", "שתייה", "לימונדה ביתית עם נענע", 16, 1, 0, 1),
    ("יין הבית", "שתייה", "כוס יין אדום או לבן", 38, 1, 0, 1),
]

DETAILS_ROW = (
    "שולחן לדוגמה", "רחוב הדוגמה 12, תל אביב", "03-0000000",
    "hello@example.com", "www.example.com", "כשרה, בשרית (נתון לדוגמה)",
)

HOURS_ROWS = [
    ("שני", "12:00", "22:00", ""),
    ("שלישי", "12:00", "22:00", ""),
    ("רביעי", "12:00", "22:00", ""),
    ("חמישי", "12:00", "23:30", ""),
    ("שישי", "11:00", "14:30", ""),
    ("שבת", "19:30", "23:30", "פתוח רק בערב"),
    ("ראשון", "12:00", "22:00", ""),
]
DAYS = [row[0] for row in HOURS_ROWS]

# תזכורת: 3 שעות לפני ההזמנה.
# הזמנה שנעשתה פחות מ-3 שעות מראש מקבלת תזכורת 15 דקות אחרי שנעשתה
REMINDER_HOURS = 3
LATE_BOOKING_DELAY_MINUTES = 15
TIME_FORMAT = "%Y-%m-%d %H:%M:%S"


def initialize_database(db_path: str = "my_restaurant.sqlite") -> None:
    """Create the tables, upgrade an older file, and fill in demo data."""
    with sqlite3.connect(db_path) as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version < DEMO_DATA_VERSION:
            # מחליפים רק את נתוני ההדגמה. טבלת ההזמנות לא נמחקת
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
        # הטבלה של המטלה, עם שתי עמודות נוספות: אזור ישיבה ובקשות מיוחדות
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
        # קובץ מגרסה קודמת: מוסיפים את העמודות החסרות בלי לאבד הזמנות
        columns = {row[1] for row in conn.execute("PRAGMA table_info(reservations)")}
        if "area" not in columns:
            conn.execute(
                "ALTER TABLE reservations ADD COLUMN area TEXT NOT NULL DEFAULT 'inside'"
            )
        if "notes" not in columns:
            conn.execute("ALTER TABLE reservations ADD COLUMN notes TEXT")

        if "reminder_sent" not in columns:
            conn.execute("ALTER TABLE reservations ADD COLUMN reminder_sent INTEGER NOT NULL DEFAULT 0")
        if "restaurant" not in columns:
            # שם המסעדה האמיתית שבה ההזמנה
            conn.execute("ALTER TABLE reservations ADD COLUMN restaurant TEXT")
        if "remind_at" not in columns:
            # מתי לשלוח את התזכורת, בשעון המקומי
            conn.execute("ALTER TABLE reservations ADD COLUMN remind_at TEXT")
        _seed_if_empty(conn)
        conn.execute(f"PRAGMA user_version = {DEMO_DATA_VERSION}")


def _seed_if_empty(conn: sqlite3.Connection) -> None:
    """Insert the demo data, only into tables that are still empty."""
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


# ---------- תפריט ופרטי המסעדה ----------

def get_menu_items(
    db_path: str, vegetarian: bool = False, spicy: bool = None,
    max_price: float = None, category: str = None
) -> List[Dict[str, Any]]:
    """Return the available dishes, optionally filtered."""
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
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(row) for row in conn.execute(sql + " ORDER BY id", params)]


def get_restaurant_details_and_hours(
    db_path: str
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Return the restaurant details row and all opening-hours rows."""
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        details = conn.execute("SELECT * FROM restaurant_details WHERE id = 1").fetchone()
        hours = conn.execute("SELECT * FROM opening_hours ORDER BY id").fetchall()
        return (dict(details) if details else {}), [dict(row) for row in hours]


# ---------- הזמנות ----------

def book_reservation(
    db_path: str, customer_name: str, date: str,
    time: str, party_size: int, contact: str = None,
    area: str = "inside", notes: str = None, restaurant: str = None
) -> int:
    """Insert a new reservation and return its ID."""
    remind_at = reminder_time(date, time)
    with sqlite3.connect(db_path) as conn:
        cursor = conn.execute(
            "INSERT INTO reservations"
            " (customer_name, date, time, party_size, contact, area, notes, remind_at, restaurant)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (customer_name, date, time, party_size, contact, area, notes, remind_at, restaurant)
        )
        return cursor.lastrowid


def update_reservation(
    db_path: str, reservation_id: int,
    party_size: int = None, date: str = None, time: str = None,
    area: str = None, notes: str = None
) -> bool:
    """Change only the given details. Return False if no confirmed booking was found."""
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
            # היום או השעה השתנו: מחשבים תזכורת חדשה, גם אם הקודמת כבר נשלחה
            new_date, new_time = conn.execute(
                "SELECT date, time FROM reservations WHERE id = ?", (reservation_id,)
            ).fetchone()
            conn.execute(
                "UPDATE reservations SET remind_at = ?, reminder_sent = 0 WHERE id = ?",
                (reminder_time(new_date, new_time), reservation_id)
            )
        return True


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
    db_path: str, date: str, time: str, ignore_id: int = None, restaurant: str = None
) -> Dict[str, int]:
    """Return the free seats per area in one restaurant, e.g. {'inside': 38, 'outside': 20, 'bar': 10}."""
    free = {area: capacity for area, (_, capacity) in AREAS.items()}
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute(
            "SELECT area, SUM(party_size) FROM reservations"
            " WHERE status = 'confirmed' AND date = ? AND time = ? AND id != ?"
            " AND IFNULL(restaurant, '') = ?"
            " GROUP BY area",
            (date, time, ignore_id or 0, restaurant or "")
        ).fetchall()
    for area, taken in rows:
        free[area] = max(0, free[area] - taken)
    return free

def reminder_time(date: str, time: str, now: datetime = None) -> str:
    """When to send the reminder: 3 hours before, or 15 minutes after booking if that is already past."""
    now = now or datetime.now()
    start = datetime.fromisoformat(f"{date} {time}")
    remind = start - timedelta(hours=REMINDER_HOURS)
    if remind < now:
        remind = now + timedelta(minutes=LATE_BOOKING_DELAY_MINUTES)
    return remind.strftime(TIME_FORMAT)


def get_reminders(db_path: str, now: datetime = None):
    """Return confirmed bookings whose reminder time has come and that have not started yet."""
    now = (now or datetime.now()).strftime(TIME_FORMAT)
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        # להזמנות ישנות אין remind_at, אז מחשבים להן 3 שעות לפני
        rows = conn.execute(
            "SELECT * FROM reservations"
            " WHERE status = 'confirmed' AND reminder_sent = 0"
            " AND COALESCE(remind_at, datetime(date || ' ' || time, '-3 hours')) <= ?"
            " AND datetime(date || ' ' || time) > ?",
            (now, now)
        ).fetchall()
        return [dict(r) for r in rows]


def mark_reminder_sent(db_path : str, reservation_id : int):
    """Remember that the reminder was sent, so it is not sent twice."""
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE reservations SET reminder_sent = 1 WHERE id = ?", (reservation_id,))
