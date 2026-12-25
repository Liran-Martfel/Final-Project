"""The owner's daily and weekly summaries: numbers, a plain-text version and an HTML email.

A summary period runs from SUMMARY_HOUR on one day to SUMMARY_HOUR on the next
(or 7 days for the weekly summary), and counts the bookings whose time falls
inside it. A table booked for 22:30 therefore counts in the next day's summary.
"""

import html
from datetime import datetime, timedelta

from my_restaurant_db import DAYS, get_bookings_between, get_events

SUMMARY_HOUR = 22
# A cancellation less than this many hours before the booking counts as last-minute.
LAST_MINUTE_HOURS = 3
TITLES = {"daily": "סיכום יומי", "weekly": "סיכום שבועי"}
COLORS = {"arrived": "#2e7d32", "no_show": "#c62828", "unmarked": "#9e9e9e",
          "cancelled": "#ef6c00", "guests": "#1565c0", "previous": "#90a4ae"}


def service_day(booking: dict) -> str:
    """Return the day a booking belongs to, as YYYY-MM-DD.

    Days end at SUMMARY_HOUR, so a booking at 22:30 belongs to the next day.
    """
    moment = datetime.fromisoformat(f"{booking['date']} {booking['time']}")
    shifted = moment + timedelta(hours=24 - SUMMARY_HOUR) - timedelta(minutes=1)
    return shifted.date().isoformat()


def period_stats(db_path: str, start: datetime, end: datetime) -> dict:
    """Count what happened to the bookings of one period.

    Args:
        db_path: Path to the restaurant's SQLite file.
        start: The start of the period, not included.
        end: The end of the period, included.

    Returns:
        Booking and guest counts: total, arrived, no_show, unmarked and cancelled,
        last-minute cancellations, activity in the period (new bookings and updates),
        and the expected guests per day.
    """
    bookings = get_bookings_between(db_path, start, end)
    confirmed = [b for b in bookings if b["status"] == "confirmed"]
    cancelled = [b for b in bookings if b["status"] == "cancelled"]

    def guests(rows):
        return sum(b["party_size"] for b in rows)

    def last_minute(booking):
        if not booking.get("cancelled_at"):
            return False  # Cancelled before the activity log existed.
        moment = datetime.fromisoformat(f"{booking['date']} {booking['time']}")
        return moment - datetime.fromisoformat(booking["cancelled_at"]) \
            < timedelta(hours=LAST_MINUTE_HOURS)

    groups = {
        "arrived": [b for b in confirmed if b.get("attendance") == "arrived"],
        "no_show": [b for b in confirmed if b.get("attendance") == "no_show"],
        "unmarked": [b for b in confirmed if not b.get("attendance")],
        "cancelled": cancelled,
    }
    per_day = {}
    for booking in confirmed:
        day = service_day(booking)
        per_day[day] = per_day.get(day, 0) + booking["party_size"]
    events = get_events(db_path, start, end)
    came = sum(b["arrived_guests"] if b.get("arrived_guests") is not None else b["party_size"]
               for b in groups["arrived"])
    return {
        "bookings": len(bookings),
        "guests": guests(bookings),
        "expected_guests": guests(confirmed),
        **{name: len(rows) for name, rows in groups.items()},
        **{f"{name}_guests": guests(rows) for name, rows in groups.items()},
        "came_guests": came,  # People who actually came, in the bookings that arrived.
        "last_minute": sum(last_minute(b) for b in cancelled),
        "new_bookings": sum(e["event"] == "reservation" for e in events),
        "updates": sum(e["event"] == "update" for e in events),
        "per_day": per_day,
    }


def percent(part: int, whole: int) -> int | None:
    """Return part of whole as a whole percentage, or None when whole is 0."""
    return round(100 * part / whole) if whole else None


def rates(stats: dict) -> dict:
    """Return the cancellation and no-show rates of a period, in percent (or None)."""
    return {
        "cancelled": percent(stats["cancelled"], stats["bookings"]),
        "no_show": percent(stats["no_show"], stats["arrived"] + stats["no_show"]),
    }


def _day_name(day: str) -> str:
    """'2027-01-15' -> 'שישי 15.01'."""
    moment = datetime.fromisoformat(day)
    return f"{DAYS[moment.weekday()]} {moment:%d.%m}"


def _last_week(before) -> str:
    """Show last week's value after this week's, e.g. ' (שבוע שעבר: 10%)'."""
    return f" (שבוע שעבר: {before})"


def build_summary(db_path: str, kind: str, start: datetime, end: datetime,
                  restaurant: str) -> dict:
    """Build the owner's summary of one period.

    Args:
        db_path: Path to the restaurant's SQLite file.
        kind: "daily" or "weekly".
        start: The start of the period, not included.
        end: The end of the period, included.
        restaurant: The restaurant name.

    Returns:
        {"subject", "text", "html", "stats"}: the email subject, a plain-text version,
        an HTML version with bar charts, and the numbers.
    """
    length = end - start
    stats = period_stats(db_path, start, end)
    upcoming = period_stats(db_path, end, end + length)
    previous = period_stats(db_path, start - length, start) if kind == "weekly" else None
    title = TITLES[kind]
    next_label = "מחר" if kind == "daily" else "בשבוע הבא"

    lines = [f"{title} של {restaurant}",
             f"הזמנות מ-{start:%d.%m.%Y %H:%M} עד {end:%d.%m.%Y %H:%M}", ""]
    if not stats["bookings"]:
        lines.append("לא היו הזמנות בתקופה הזו.")
    else:
        def count(name):
            """'2 (6 סועדים)', or just '0' when there are none."""
            number = stats[name]
            people = stats["guests"] if name == "bookings" else stats[f"{name}_guests"]
            return f"{number} ({people} סועדים)" if number else "0"

        last_minute = f", מתוכן {stats['last_minute']} ברגע האחרון" if stats["last_minute"] else ""
        arrived = count("arrived")
        if stats["arrived"] and stats["came_guests"] != stats["arrived_guests"]:
            arrived = (f"{stats['arrived']} ({stats['came_guests']} סועדים "
                       f"מתוך {stats['arrived_guests']} שהוזמנו)")
        lines += [
            f"📅 הזמנות: {count('bookings')}",
            f"✅ הגיעו: {arrived}",
            f"🚫 לא הגיעו: {count('no_show')}",
            f"❓ לא סומנו: {count('unmarked')}",
            f"❌ בוטלו: {count('cancelled')}{last_minute}",
        ]
    lines += ["", f"🆕 הזמנות חדשות שנעשו בתקופה: {stats['new_bookings']}",
              f"✏️ עדכונים: {stats['updates']}"]

    if kind == "weekly":
        now_rates, old_rates = rates(stats), rates(previous)

        def shown(value):
            return "אין נתונים" if value is None else f"{value}%"

        busiest = max(stats["per_day"].items(), key=lambda item: item[1], default=None)
        average = round(stats["guests"] / stats["bookings"], 1) if stats["bookings"] else 0
        lines += [
            "",
            f"👥 סועדים בלי ביטולים: {stats['expected_guests']}"
            + _last_week(previous["expected_guests"]),
            f"📉 אחוז ביטולים: {shown(now_rates['cancelled'])}"
            + _last_week(shown(old_rates["cancelled"])),
            f"📉 אחוז אי-הגעה, מתוך ההזמנות שסומנו: {shown(now_rates['no_show'])}"
            + _last_week(shown(old_rates["no_show"])),
            f"🍽️ ממוצע סועדים להזמנה: {average}",
        ]
        missing = stats["arrived_guests"] - stats["came_guests"]
        if missing > 0:
            lines.append(f"🪑 מקומות שנשארו ריקים בהזמנות שהגיעו חלקית: {missing}")
        if busiest:
            lines.append(f"🔥 היום העמוס: {_day_name(busiest[0])} ({busiest[1]} סועדים)")

    lines += ["", f"📌 {next_label}: {upcoming['bookings'] - upcoming['cancelled']} הזמנות, "
                  f"{upcoming['expected_guests']} סועדים"]
    text = "\n".join(lines)
    subject = f"{title} - {restaurant} - {end:%d.%m.%Y}"
    return {"subject": subject, "text": text, "stats": stats,
            "html": _html(title, restaurant, start, end, stats, upcoming, previous,
                          next_label, text)}


def _bar_rows(rows: list) -> str:
    """HTML table rows with a horizontal bar each: rows of (label, value, color, max).

    The bars are table cells with a bgcolor, not styled divs: email programs such as
    Gmail drop much of a page's CSS, but they all keep table cells and their colors.
    """
    out = []
    for label, value, color, top in rows:
        width = 0 if not top or not value else max(2, round(100 * value / top))
        if width:
            rest = f'<td width="{100 - width}%" style="font-size:0">&nbsp;</td>' if width < 100 else ""
            bar = ('<table width="100%" cellpadding="0" cellspacing="0" border="0"><tr>'
                   f'<td width="{width}%" height="16" bgcolor="{color}" style="font-size:0">&nbsp;</td>'
                   f"{rest}</tr></table>")
        else:
            bar = "&nbsp;"
        out.append(
            "<tr>"
            f'<td style="padding:3px 8px;white-space:nowrap">{html.escape(label)}</td>'
            f'<td width="100%" style="padding:3px 0">{bar}</td>'
            f'<td style="padding:3px 8px;font-weight:bold">{"" if value is None else value}</td>'
            "</tr>"
        )
    return ('<table width="100%" cellpadding="0" cellspacing="0" border="0" dir="rtl">'
            + "".join(out) + "</table>")


def _html(title, restaurant, start, end, stats, upcoming, previous, next_label, text) -> str:
    """Build the HTML email: the summary text, and bar charts under it."""
    body = html.escape(text).replace("\n", "<br>")
    charts = []
    if stats["bookings"]:
        top = stats["bookings"]
        charts.append("<h3>מה קרה להזמנות</h3>" + _bar_rows([
            ("הגיעו", stats["arrived"], COLORS["arrived"], top),
            ("לא הגיעו", stats["no_show"], COLORS["no_show"], top),
            ("לא סומנו", stats["unmarked"], COLORS["unmarked"], top),
            ("בוטלו", stats["cancelled"], COLORS["cancelled"], top),
        ]))
    if previous is not None:
        if stats["per_day"]:
            top = max(stats["per_day"].values())
            charts.append("<h3>סועדים לפי יום</h3>" + _bar_rows([
                (_day_name(day), guests, COLORS["guests"], top)
                for day, guests in sorted(stats["per_day"].items())
            ]))
        now_rates, old_rates = rates(stats), rates(previous)
        comparison = [
            ("סועדים השבוע", stats["expected_guests"], COLORS["guests"]),
            ("סועדים שבוע שעבר", previous["expected_guests"], COLORS["previous"]),
        ]
        top = max(value for _, value, _ in comparison)
        charts.append("<h3>השוואה לשבוע שעבר</h3>"
                      + _bar_rows([(label, value, color, top)
                                   for label, value, color in comparison]))
        percent_rows = [
            (label, value, color, 100) for label, value, color in (
                ("ביטולים השבוע %", now_rates["cancelled"], COLORS["cancelled"]),
                ("ביטולים שבוע שעבר %", old_rates["cancelled"], COLORS["previous"]),
                ("אי-הגעה השבוע %", now_rates["no_show"], COLORS["no_show"]),
                ("אי-הגעה שבוע שעבר %", old_rates["no_show"], COLORS["previous"]),
            ) if value is not None
        ]
        if percent_rows:
            charts.append("<h3>אחוזים</h3>" + _bar_rows(percent_rows))
    return (
        '<div dir="rtl" style="font-family:Arial,sans-serif;font-size:15px;'
        'line-height:1.6;max-width:600px">'
        f"<p>{body}</p>{''.join(charts)}</div>"
    )
