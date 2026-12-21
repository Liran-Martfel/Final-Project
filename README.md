# Final Project – Advanced AI

Final project for the Advanced AI course: NLP theory, a vector database with ChromaDB, a RAG pipeline that answers questions about a Word document, and a restaurant AI agent that books tables and sends n8n notifications.

## Contents

| Assignment | File | Description |
|---|---|---|
| 1 – Theory | `פרויקט גמר - משימה ראשונה שאלות תאורטיות.pdf` | Answers to theoretical NLP questions (tokenization, stemming vs. lemmatization, TF-IDF and more) |
| 2 – Vector Database | `Final_project_Assignment_2_Vector_database.ipynb` | Semantic search over movie descriptions with ChromaDB |
| 3 – RAG with a Word Document | [`Assignment_3_RAG_Word_Document/`](Assignment_3_RAG_Word_Document/) | RAG pipeline that loads a `.docx`, stores it in ChromaDB and answers questions about it with an LLM |
| 4 – Restaurant AI Agent + n8n | [`Assignment_4_Restaurant_AI_Agent/`](Assignment_4_Restaurant_AI_Agent/) | Chatbot that books, updates and cancels tables in SQLite, checks real menus and opening hours online, and notifies n8n |

---

## Assignment 2 – Vector Database

- Stores 26 movie descriptions, with year and genre metadata, in a ChromaDB collection.
- Uses local embeddings (`all-MiniLM-L6-v2` via SentenceTransformers). No API key is needed.
- Runs 8 meaning-based queries and prints the top 3 matches with their L2 distance and metadata.
- Ends with a short analysis: the most relevant query, a good conceptual match, and a suggested relevance threshold (~0.68).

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

A Hebrew chatbot, in a Gradio web UI or the terminal, that manages table reservations stored in SQLite. Full details are in the [assignment folder's README](Assignment_4_Restaurant_AI_Agent/README.md) (in Hebrew).

- **Intent routing:** Gemini classifies each message as reservation, update, cancellation, my bookings, menu, hours or general.
- **Detail extraction:** Gemini pulls the restaurant, name, date, time, party size, phone, seating area and special requests from natural language, over several messages if needed.
- **Real restaurant data:** menu and opening-hours questions are answered with Google Search through Gemini, with sources. Bookings are checked against the restaurant's real opening hours for that day.
- **Bookings in SQLite:** `book_reservation()`, `cancel_reservation()` (soft delete), `get_reservations()`, plus update, seat availability per restaurant and area, and lookup by phone.
- **n8n webhooks:** every booking, cancellation and reminder is POSTed to n8n with an `event` field. The call has a 5-second timeout and never crashes the chatbot.
- **Reminders:** 3 hours before the booking, or 15 minutes after it was made if that is less than 3 hours ahead. Changing the date or time schedules a new reminder.
- **Tests:** 44 automated tests that run without calling Gemini.

## Tech stack

Python · LangChain · ChromaDB · Google Gemini · SentenceTransformers · Jupyter Notebook · Gradio · SQLite · n8n
