"""Check which Gemini models work with your API key.

The chatbot uses only gemini-3.5-flash-lite. The other models are listed for comparison.

Run:
    py check_gemini.py
"""
import os
from pathlib import Path

from dotenv import load_dotenv
from langchain_google_genai import ChatGoogleGenerativeAI

load_dotenv(Path(__file__).parent / ".env")
api_key = os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY")
if not api_key:
    raise SystemExit("לא נמצא מפתח בקובץ .env")

MODELS = ["gemini-3.5-flash-lite", "gemini-2.5-flash", "gemini-2.5-flash-lite"]

for model_name in MODELS:
    model = ChatGoogleGenerativeAI(model=model_name, api_key=api_key, max_retries=0)
    try:
        model.invoke("What is the capital of France? Answer in one word.")
        print(f"{model_name:<24} OK")
    except Exception as error:
        text = str(error)
        reason = "429 quota" if "429" in text else text[:120]
        if "limit: 0" in text or "limit:0" in text:
            reason += " (limit 0: not allowed on this plan)"
        print(f"{model_name:<24} FAILED: {reason}")
