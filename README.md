# Final Project – Advanced AI

[![Tests](https://github.com/Liran-Martfel/Final-Project/actions/workflows/tests.yml/badge.svg)](https://github.com/Liran-Martfel/Final-Project/actions/workflows/tests.yml)

Final project for the Advanced AI course: NLP theory, a vector database with ChromaDB, a RAG pipeline that answers questions about a Word document, and a restaurant AI agent that books tables and sends n8n notifications.

## Contents

| Assignment | File | Description |
|---|---|---|
| 1 – Theory | [`Final_project_Assignment_1_Theory_Questions.pdf`](Final_project_Assignment_1_Theory_Questions.pdf) | Answers to theoretical NLP questions (tokenization, stemming vs. lemmatization, TF-IDF and more) |
| 2 – Vector Database | [`Assignment_2_Vector_Database/`](Assignment_2_Vector_Database/) | Semantic search over movie descriptions with ChromaDB |
| 3 – RAG with a Word Document | [`Assignment_3_RAG_Word_Document/`](Assignment_3_RAG_Word_Document/) | RAG pipeline that loads a `.docx`, stores it in ChromaDB and answers questions about it with an LLM |
| 4 – Restaurant AI Agent + n8n | [`Assignment_4_Restaurant_AI_Agent/`](Assignment_4_Restaurant_AI_Agent/) | Restaurant booking chatbot (Telegram, Gradio) with SQLite and an n8n workflow that sends Telegram, email and owner summaries |

---

## Assignment 2 – Vector Database

All files for this assignment are in [`Assignment_2_Vector_Database/`](Assignment_2_Vector_Database/): the notebook `Final_project_Assignment_2_Vector_database.ipynb` and the screenshots.

- Stores 26 movie descriptions, with year and genre metadata, in a ChromaDB collection.
- Uses local embeddings (`all-MiniLM-L6-v2` via SentenceTransformers). No API key is needed.
- Runs 8 meaning-based queries and prints the top 3 matches with their L2 distance and metadata.
- Ends with a short analysis: the most relevant query, a good conceptual match, and a suggested relevance threshold (~0.68).

**Query results with distances** (screenshots of the notebook output):

![Queries 1-3](Assignment_2_Vector_Database/screenshots/query_results_1.png)
![Queries 4-6](Assignment_2_Vector_Database/screenshots/query_results_2.png)
![Queries 7-8](Assignment_2_Vector_Database/screenshots/query_results_3.png)

---

## Assignment 3 – RAG: Chat with a Word Document

All files for this assignment are in [`Assignment_3_RAG_Word_Document/`](Assignment_3_RAG_Word_Document/): the notebook `Final_project_Assignment_3_RAG - Chat with a Word Document.ipynb`, the document, and the screenshots.

### Pipeline

1. **Load:** `AI_Global_Economy_and_Future_of_Work_EN.docx` is loaded with `Docx2txtLoader`.
2. **Chunk:** `RecursiveCharacterTextSplitter` (`chunk_size=500`, `chunk_overlap=60`) splits it into 56 chunks.
3. **Embed and store:** `gemini-embedding-001` embeddings are stored in ChromaDB.
4. **Retrieve:** the 5 most relevant chunks are retrieved for each question.
5. **Answer:** `gemini-2.5-flash` answers from the retrieved chunks through LangChain's `RetrievalQA`.

For each question the notebook prints the LLM answer and the top 3 retrieved chunks, so you can see that each answer comes from the document.

### The document

A 7-page economic review of AI's impact on the global economy, the labor market and personal finances. It is based on data from the IMF, OECD, Stanford HAI, ILO and WEF.

### Questions asked

1. What percentage of firms adopted AI in 2025 according to the OECD?
2. How has AI affected employment among young software developers?
3. How many jobs will be created and lost by 2030 according to the World Economic Forum?
4. What risks does AI pose to financial stability according to the IMF?
5. What policy approaches are proposed to deal with changes in the labor market?
6. How could AI affect people's personal finances, such as wages, prices and pensions?
7. Which types of work are least likely to be replaced by AI, according to the document?

Screenshots of the answers and retrieved context are in [`Assignment_3_RAG_Word_Document/screenshots/`](Assignment_3_RAG_Word_Document/screenshots/).

### Note on the LLM provider

The assignment template uses OpenAI. This project uses **Google Gemini** instead, for both embeddings and the chat model. The pipeline is the same; only the embedding and LLM classes change:

| Template (OpenAI) | This project (Gemini) |
|---|---|
| `OpenAIEmbeddings()` | `GoogleGenerativeAIEmbeddings(model="models/gemini-embedding-001")` |
| `ChatOpenAI(model="gpt-4o-mini")` | `ChatGoogleGenerativeAI(model="gemini-2.5-flash")` |

### An example of a RAG mistake

In question 5 the model lists "the accelerationist approach" as a third policy approach. In the document, that is a viewpoint on the pace of change, not a policy approach. The real third approach, "Redefining distinctive human value", was not among the retrieved chunks. This shows a known limit of RAG: the answer can only be as good as the chunks the retriever finds.

### Running it yourself

1. Install the packages:
   ```
   pip install langchain-google-genai langchain-community langchain-text-splitters langchain-classic chromadb docx2txt python-dotenv
   ```
2. Get a free Gemini API key from [Google AI Studio](https://aistudio.google.com/app/apikey).
3. Create a file named `env` with one line:
   ```
   GEMINI_API_KEY=your_key_here
   ```
   This file is not in the repository. Never commit your API key.
4. Update the two file paths in the first cell (`load_dotenv(...)` and `Docx2txtLoader(...)`) to point to where your `env` file and the `.docx` file are.
5. Run the cells in order.

## Assignment 4 – Restaurant AI Agent + n8n

The booking system of one restaurant (Eat meat), with a Hebrew chatbot in a Telegram bot, a Gradio web UI or the terminal. Bookings are stored in SQLite, and every event is sent to an n8n workflow that notifies the customer and the owner. Full details, with screenshots, are in the [assignment folder's README](Assignment_4_Restaurant_AI_Agent/README.md) (in Hebrew).

The bot and n8n run 24/7 on a free-tier Google Cloud server (Compute Engine `e2-micro`), with the bot as a systemd service and a nightly backup to Cloud Storage ([`cloud/`](Assignment_4_Restaurant_AI_Agent/cloud/)).

- **Intent routing:** Gemini classifies each message as reservation, update, cancellation, my bookings, menu, hours, goodbye or general.
- **Detail extraction:** Gemini pulls the name, date, time, party size, phone, seating area, special requests and email from natural language, over several messages if needed.
- **Restaurant data from the database:** the name, menu, details and opening hours come from SQLite. Menu questions are answered by filtering the menu with SQL and letting Gemini phrase the answer (RAG over structured data). Bookings are checked against the opening hours, with the last booking an hour before closing.
- **Bookings in SQLite:** `book_reservation()`, `cancel_reservation()` (soft delete), `get_reservations()`, plus updates, seats per area, lookup by phone, and an activity log.
- **n8n workflow** (`n8n/restaurant_workflow.json`): a webhook routes each event with IF nodes. Customers get Telegram messages and HTML emails with an "add to Google Calendar" link; the owner gets a Telegram message for every booking, update and cancellation. All sending nodes retry on failure.
- **Reminders:** 3 hours before the booking, or 15 minutes after it was made if that is less than 3 hours ahead.
- **Owner tools:** attendance buttons in Telegram (all came, no show, some came), and daily and weekly email summaries with arrivals, no-shows, last-minute cancellations, a comparison with last week and charts.
- **Privacy:** booking numbers are shown only to the owner, and every new request asks for the phone again.
- **Tests:** 101 automated tests that run without calling Gemini.

## Automated checks (GitHub Actions)

Every push to the repository runs four checks on a clean GitHub machine ([`.github/workflows/tests.yml`](.github/workflows/tests.yml)). A green check next to a commit means all four passed.

- **`restaurant-tests`:** runs the 101 tests of the restaurant bot. They need no API keys, so they also prove the code works on any machine, not only on mine.
- **`secret-scan`:** scans every file and the whole commit history with gitleaks. It fails if an API key, token or password was committed, even one that was later deleted.
- **`code-style`:** checks all the Python code and notebooks with ruff. It catches real mistakes such as unused imports, undefined names and syntax errors.
- **`n8n-workflow`:** checks that the exported n8n workflow is valid and its connections are complete ([`check_n8n_workflow.py`](.github/scripts/check_n8n_workflow.py)). It also fails if the file still holds private data, such as a real Telegram chat ID or an email address.

## Tech stack

Python · LangChain · ChromaDB · Google Gemini · SentenceTransformers · Jupyter Notebook · Gradio · SQLite · n8n · Docker · Telegram Bot API · GitHub Actions · Google Cloud (Compute Engine, Cloud Storage)
