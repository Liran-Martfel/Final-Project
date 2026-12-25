# צ'אטבוט הזמנות למסעדה, עם התראות ב-n8n

מערכת ההזמנות של המסעדה Eat meat. הלקוחות מזמינים, מעדכנים ומבטלים שולחן בשפה חופשית, בדפדפן או בטלגרם, ושואלים על התפריט ועל שעות הפתיחה.
התפריט, פרטי המסעדה, שעות הפתיחה וההזמנות נשמרים במסד הנתונים של המסעדה. כל הזמנה, עדכון, ביטול ותזכורת נשלחים ל-`n8n`, ששולח הודעות ללקוח ולבעל המסעדה.

## איפה כל דרישה של המטלה

| הדרישה | איפה |
|---|---|
| טבלת `reservations` בתוך `initialize_database()` | `my_restaurant_db.py` |
| הפונקציות `book_reservation()`, ‏`cancel_reservation()` ו-`get_reservations()` | `my_restaurant_db.py` |
| הסיווג `classify_question()` עם `reservation` ו-`cancellation` | `my_restaurant_chatbot.py` |
| שליפת שם, תאריך, שעה וכמות עם LLM, בפורמט `JSON` | `_collect()` ב-`my_restaurant_chatbot.py` |
| שליפת מספר ההזמנה לביטול עם LLM (בונוס) | `_collect()` ו-`_find_booking()` |
| הפונקציה `_notify_n8n()`, עם `event` ו-timeout של 5 שניות | `my_restaurant_chatbot.py` |
| ‏workflow ב-`n8n`: ‏Webhook, ‏IF והודעה שונה לכל ענף | `n8n/restaurant_workflow.json` |
| התראה אמיתית ב-Gmail ובטלגרם (בונוס) | `n8n/restaurant_workflow.json` |
| המסך בדפדפן (בדף המטלה: `restaurant_chatbot_app.py`) | `my_restaurant_gradio.py` |

## הרצה

התקנה חד-פעמית:

```
py -m pip install langchain-core langchain-google-genai gradio python-dotenv
```

בקובץ `.env`, באותה תיקייה:

```
GOOGLE_API_KEY=המפתח-שלך
N8N_WEBHOOK_URL=http://localhost:5678/webhook/restaurant
TELEGRAM_BOT_TOKEN=הטוקן-מ-BotFather
OWNER_EMAIL=המייל-של-בעל-המסעדה
OWNER_TELEGRAM_CHAT_ID=מזהה-השיחה-של-בעל-המסעדה
```

רק השורה הראשונה חובה. השאר נחוצות ל-`n8n`, לטלגרם ולסיכומים לבעל המסעדה.

| מה להריץ | הפקודה |
|---|---|
| ‏`n8n` ב-Docker | `docker compose up -d`, מתוך התיקייה `n8n` |
| מסך בדפדפן | `py my_restaurant_gradio.py` |
| בוט טלגרם | `py my_restaurant_telegram.py` |
| שיחה בטרמינל | `py my_restaurant_chatbot.py` |
| בדיקות אוטומטיות | `py -m unittest test_restaurant` |
| אירוע בדיקה ל-`n8n` | `py test_n8n.py reservation` |
| סיכום בדיקה לבעל המסעדה | `py test_n8n.py daily_summary` |
| בדיקת המפתח של Gemini | `py check_gemini.py` |

**ייבוא ה-workflow:** ב-`n8n`, תפריט ה-workflow ‏(`⋯`) ‏← `Import JSON`, ובחירת `n8n/restaurant_workflow.json`. אחרי הייבוא צריך לחבר credentials משלכם ל-Gmail ולטלגרם, ולשים במקום `YOUR_CHAT_ID` את מזהה השיחה של בעל המסעדה.

## הקבצים

| הקובץ | התפקיד |
|---|---|
| `my_restaurant_db.py` | הטבלאות, נתוני המסעדה והשאילתות |
| `my_restaurant_chatbot.py` | הבנת הבקשה, ביצוע הפעולות, השליחה ל-`n8n` והתזכורות |
| `my_restaurant_summary.py` | הסיכום היומי והשבועי לבעל המסעדה, כולל גרפים |
| `my_restaurant_gradio.py` | המסך בדפדפן |
| `my_restaurant_telegram.py` | בוט הטלגרם, כולל הכפתורים של בעל המסעדה |
| `test_restaurant.py` | הבדיקות האוטומטיות |
| `test_n8n.py` | שליחת אירוע בדיקה ל-`n8n` |
| `n8n/docker-compose.yml` | הרצת `n8n` ב-Docker |
| `n8n/restaurant_workflow.json` | ה-workflow, לייבוא ל-`n8n` |
| `my_restaurant.sqlite` | הנתונים עצמם. נוצר לבד בהרצה הראשונה |

## המסלול של הודעה

1. הפונקציה `classify_question` שולחת את ההודעה ל-Gemini ומקבלת קטגוריה.
2. הפונקציה `_collect` מבקשת מ-Gemini את הפרטים בפורמט `JSON` ובודקת אותם.
3. הפונקציה `_check_table` בודקת במסד את שעות הפתיחה ואת המקום הפנוי.
4. הצ'אטבוט שואל על בקשה מיוחדת ועל מייל, מציג סיכום ומחכה ל"כן".
5. הפונקציה `_execute` שומרת במסד, רושמת את הפעולה ביומן, ושולחת את האירוע ל-`n8n`.

## האירועים ב-`n8n`

| האירוע | ללקוח | לבעל המסעדה |
|---|---|---|
| הזמנה | טלגרם ומייל, עם קישור להוספה ליומן Google | הודעת טלגרם |
| עדכון | מה השתנה והפרטים החדשים, עם קישור ליומן | הודעת טלגרם |
| ביטול | אישור ביטול | הודעת טלגרם |
| תזכורת | טלגרם, 3 שעות לפני ההזמנה | כלום |
| סיכום יומי ושבועי | כלום | מייל עם מספרים וגרפים |

ללקוח נשלח רק מה שהוא נתן: מייל אם נתן מייל, וטלגרם אם הזמין דרך הבוט.

## בעל המסעדה

- **הודעה על כל הזמנה, עדכון וביטול,** בטלגרם.
- **סימון הגעה:** כותבים לבוט `הזמנות היום`, וכל הזמנה מגיעה עם כפתורים: כולם הגיעו, לא הגיעו, או הגיעו חלק.
- **סיכום יומי:** כל יום ב-22:00, על ההזמנות שהשעה שלהן בין 22:00 אתמול ל-22:00 היום: כמה הגיעו, כמה לא, כמה בוטלו וכמה מהביטולים היו ברגע האחרון, וכמה צפויים מחר.
- **סיכום שבועי:** במוצאי שבת ב-22:00, עם אחוזי ביטול ואי-הגעה, השוואה לשבוע הקודם, היום העמוס וגרפים.
- רק השיחה של בעל המסעדה רואה מספרי הזמנה ויכולה לסמן הגעה.

## צילומי מסך

**ה-workflow ב-`n8n`:**

![workflow](screenshots/00_n8n_workflow.png)

**הרצות ב-`n8n`: ה-Webhook מקבל את האירועים, וכל ההרצות הצליחו:**

![הרצות](screenshots/07_n8n_executions.png)

**אישור הזמנה במייל, עם קישור ליומן:**

![אישור הזמנה](screenshots/01_booking_email.png)

**הקישור פותח את Google Calendar עם פרטי ההזמנה:**

![הוספה ליומן](screenshots/02_booking_calendar.png)

**עדכון הזמנה, עם מה שהשתנה:**

![עדכון הזמנה](screenshots/03_update_email.png)

**ביטול הזמנה:**

![ביטול הזמנה](screenshots/04_cancellation_email.png)

**סיכום יומי לבעל המסעדה:**

![סיכום יומי](screenshots/05_owner_daily_summary.png)

**סיכום שבועי לבעל המסעדה, עם גרפים:**

![סיכום שבועי](screenshots/06_owner_weekly_summary.png)

## מגבלות

- המקום הפנוי נספר לכל שעה בנפרד: הזמנה ל-19:00 לא תופסת מקום ב-19:30.
- הזיהוי הוא לפי טלפון בלבד, בלי קוד אימות.
- ההזמנה האחרונה היא שעה לפני הסגירה.
