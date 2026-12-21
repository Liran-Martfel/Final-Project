"""מסך צ'אט בדפדפן. מריצים את הקובץ הזה במקום את הטרמינל."""
import threading
from pathlib import Path

import gradio as gr
from dotenv import load_dotenv

from my_restaurant_chatbot import RestaurantChatbot, reminder_loop
from my_restaurant_db import initialize_database

FOLDER = Path(__file__).parent
DB_PATH = str(FOLDER / "my_restaurant.sqlite")

# לכל חלון דפדפן יש צ'אטבוט משלו, כדי שבקשות של אנשים שונים לא יתערבבו
bots = {}


def chat(message, history, request: gr.Request):
    """Gradio calls this function for every message the user sends."""
    if request.session_hash not in bots:
        bots[request.session_hash] = RestaurantChatbot(DB_PATH)
    try:
        return bots[request.session_hash].answer(message)
    except Exception as error:
        print("שגיאה:", error)
        return "משהו השתבש. הפרטים מופיעים בטרמינל."


demo = gr.ChatInterface(
    fn=chat,
    title="צ'אטבוט מסעדה",
    chatbot=gr.Chatbot(rtl=True),
    textbox=gr.Textbox(placeholder="כתוב הודעה...", rtl=True),
    examples=["מה יש בתפריט?", "מתי אתם פתוחים בשבת?", "אני רוצה להזמין שולחן"],
)

if __name__ == "__main__":
    load_dotenv(FOLDER / ".env")
    initialize_database(DB_PATH)
    threading.Thread(target=reminder_loop, args=(DB_PATH,), daemon=True).start()  # בודק תזכורות פעם בדקה
    demo.launch(server_port=7861, inbrowser=True)