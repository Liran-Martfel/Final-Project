"""A chat screen in the browser, for the restaurant chatbot.

Run:
    py my_restaurant_gradio.py
"""
import threading
from pathlib import Path

import gradio as gr
from dotenv import load_dotenv

from my_restaurant_chatbot import RestaurantChatbot, reminder_loop
from my_restaurant_db import initialize_database

FOLDER = Path(__file__).parent
DB_PATH = str(FOLDER / "my_restaurant.sqlite")

# One chatbot per browser session, so requests of different people never mix.
bots = {}


def chat(message, history, request: gr.Request):
    """Answer one message. Gradio calls this for every message the user sends.

    Args:
        message: The user's message.
        history: The conversation so far. Unused: each chatbot keeps its own state.
        request: The Gradio request, used to tell browser sessions apart.

    Returns:
        The chatbot's reply.
    """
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
    # Check for due reminders once a minute, in the background.
    threading.Thread(target=reminder_loop, args=(DB_PATH,), daemon=True).start()
    demo.launch(server_port=7861, inbrowser=True)
