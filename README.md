# Botivate AI

> A conversational AI assistant backed by LangGraph + Cerebras (Llama 3.1) that answers questions from Google Sheets data, generates reports, and creates tasks — served through a clean FastAPI backend and a pure HTML/CSS/JS frontend.

---

## Project Structure

```
botivate-ai/
├── backend/
│   ├── app/
│   │   ├── __init__.py
│   │   ├── main.py              ← FastAPI app factory + lifespan
│   │   ├── sheets.py            ← Google Sheets client (gspread)
│   │   ├── schemas.py           ← Pydantic request / response models
│   │   ├── api/
│   │   │   ├── __init__.py
│   │   │   └── routes.py        ← POST /chat + /chat/stream endpoints
│   │   ├── core/
│   │   │   ├── __init__.py
│   │   │   └── config.py        ← All env vars in one place
│   │   └── agent/
│   │       ├── __init__.py
│   │       ├── state.py         ← AgentState TypedDict + intent models
│   │       ├── tools.py         ← Custom LangChain @tool functions
│   │       ├── nodes.py         ← All LangGraph node functions
│   │       ├── edges.py         ← Conditional edge / routing functions
│   │       └── graph.py         ← StateGraph compilation (build_agent)
│   ├── service_account.json     ← Google Service Account key (NOT committed)
│   ├── .env.example
│   └── requirements.txt
│
├── frontend/
│   ├── index.html               ← Semantic HTML shell
│   ├── css/
│   │   └── style.css            ← All styles
│   └── js/
│       ├── config.js            ← API URL + constants
│       ├── ui.js                ← DOM helpers (addMessage, buildChatHistory…)
│       ├── api.js               ← fetch wrapper for the backend
│       └── app.js               ← Event wiring + main logic
│
└── README.md
```

---

## Architecture

```
Browser (frontend)
      │  POST /chat/stream  { question, chat_history }
      ▼
FastAPI (backend/app/main.py)
      │
      └─► POST /chat/stream  →  routes.py
                │
                └─► LangGraph Agent (agent/graph.py)
                          │
                    ┌─────▼──────┐
                    │  classify  │  intent: SheetQuery | TaskCreation | Conversation
                    └─────┬──────┘
                 ┌────────┼────────────┐
          Sheet Query   Task Flow    Conversation
                │          │            │
         fetch_data    analyze /    handle_conversation
         (Google       followup /   (tools: datetime)
          Sheets)      create_task
         summarize        │
                │         │
              answer    answer
                │
      ◄─────────────── SSE { "chunk": "…" }
```

---

## Prerequisites

| Requirement                  | Version |
|-----------------------------|---------|
| Python                      | 3.11+   |
| Google Cloud Service Account | —       |
| Cerebras API Key             | —       |

---

## Getting the `service_account.json`

Follow these steps to create a Google Cloud service account and get the JSON key file:

### Step 1: Create a Google Cloud Project
1. Go to [Google Cloud Console](https://console.cloud.google.com/)
2. Click the project dropdown at the top → **New Project**
3. Enter a name (e.g., `botivate-sheets`) and click **Create**
4. Select the newly created project

### Step 2: Enable Required APIs
1. Go to **APIs & Services → Library**
2. Search for **"Google Sheets API"** → Click it → Click **Enable**
3. Search for **"Google Drive API"** → Click it → Click **Enable**

### Step 3: Create a Service Account
1. Go to **APIs & Services → Credentials**
2. Click **Create Credentials → Service Account**
3. Enter a name (e.g., `botivate-sheets-bot`) and click **Create and Continue**
4. Skip the optional role and access steps → Click **Done**

### Step 4: Download the JSON Key
1. Click on the service account you just created
2. Go to the **Keys** tab
3. Click **Add Key → Create new key → JSON → Create**
4. A JSON file will be downloaded — save it as `service_account.json` in the `backend/` directory

### Step 5: Share Your Google Sheet
1. Open the downloaded `service_account.json` and copy the `client_email` value (e.g., `botivate-sheets-bot@your-project.iam.gserviceaccount.com`)
2. Open your Google Sheet in the browser
3. Click **Share** → paste the `client_email` → give **Editor** access → Click **Send**

---

## Backend Setup

### 1. Clone & create a virtual environment

```bash
cd botivate-ai/backend
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
```

### 2. Install dependencies

```bash
pip install -r requirements.txt
```

### 3. Configure environment variables

```bash
cp .env.example .env
```

Open `.env` and fill in:

```env
GOOGLE_SHEET_URL=https://docs.google.com/spreadsheets/d/YOUR_SHEET_ID/edit
CEREBRAS_API_KEY=csk-...
```

Make sure `service_account.json` is in the `backend/` directory (see [Getting the service_account.json](#getting-the-service_accountjson) above).

All available settings:

| Variable                       | Required | Default                | Description                                   |
|-------------------------------|----------|------------------------|-----------------------------------------------|
| `GOOGLE_SHEET_URL`            | ✅ Yes   | —                      | Full URL of the Google Sheet                  |
| `GOOGLE_SERVICE_ACCOUNT_FILE` | No       | `service_account.json` | Path to Google Service Account JSON key file  |
| `CEREBRAS_API_KEY`            | ✅ Yes   | —                      | Your Cerebras API key                         |
| `LLM_MODEL`                   | No       | `llama3.1-8b`          | Cerebras model name                           |
| `LLM_TEMPERATURE`             | No       | `0`                    | LLM temperature (0 = deterministic)           |
| `ALLOWED_ORIGINS`             | No       | `*`                    | Comma-separated CORS origins                  |

### 4. Start the server

```bash
uvicorn app.main:app --reload --port 8000
```

The API is now live at **http://localhost:8000**

#### Available endpoints

| Method | Path           | Description                     |
|--------|---------------|---------------------------------|
| POST   | `/chat`        | Main chat endpoint              |
| POST   | `/chat/stream` | Streaming chat (SSE)            |
| GET    | `/health`      | Returns `{"status": "ok"}`      |
| HEAD   | `/`            | Uptime / load-balancer check    |
| GET    | `/`            | Serves the frontend             |

#### Example request

```bash
curl -X POST http://localhost:8000/chat \
  -H "Content-Type: application/json" \
  -d '{
    "question": "How many pending tasks are there?",
    "chat_history": []
  }'
```

---

## Frontend Setup

The frontend is a **static site** — no build step required. It is served automatically by the backend at `/`.

### Changing the backend URL

Edit **`frontend/js/config.js`**:

```js
const CONFIG = {
    API_BASE_URL: "http://localhost:8000",   // ← change this
    ...
};
```

| Environment    | Value                                |
|----------------|--------------------------------------|
| Local dev      | `"http://localhost:8000"`            |
| Production     | `"https://your-api.yourdomain.com"`  |

The footer displays **Powered by [Botivate](https://botivate.in)**.

---

## Agent Logic

The agent is a [LangGraph](https://github.com/langchain-ai/langgraph) `StateGraph` with the following nodes:

| Node                   | Responsibility                                                  |
|------------------------|-----------------------------------------------------------------|
| `classify_intent`      | Routes to SheetQuery / TaskCreation / Conversation              |
| `handle_conversation`  | Small talk, greetings, general knowledge                        |
| `fetch_data`           | Decides which Google Sheet tab to query, fetches & filters data |
| `summarize_result`     | Converts raw sheet data into a readable Markdown answer         |
| `handle_error`         | Apologises gracefully after > 3 failed fetch retries            |
| `analyze_query`        | Extracts task fields from the conversation                      |
| `ask_followup`         | Asks for missing task fields one at a time                      |
| `create_task`          | Appends the completed task as a new row in Google Sheets        |

---

## Adding / Modifying Agent Behaviour

| What you want to change       | File to edit                          |
|-------------------------------|---------------------------------------|
| Intent classification logic   | `backend/app/agent/nodes.py`          |
| Data fetch / tab selection    | `backend/app/agent/nodes.py`          |
| Routing / retry logic         | `backend/app/agent/edges.py`          |
| Graph topology                | `backend/app/agent/graph.py`          |
| New custom tools               | `backend/app/agent/tools.py`          |
| Google Sheets integration     | `backend/app/sheets.py`              |
| API request/response schema   | `backend/app/schemas.py`              |
| CORS / env config             | `backend/app/core/config.py`          |
| Frontend API URL              | `frontend/js/config.js`               |
| Frontend UI / styles          | `frontend/css/style.css`              |
| Frontend DOM helpers          | `frontend/js/ui.js`                   |

---

## Troubleshooting

| Symptom                                  | Likely cause & fix                                                          |
|------------------------------------------|-----------------------------------------------------------------------------|
| `GOOGLE_SHEET_URL is not set`            | Missing `.env` file or env var — copy `.env.example` and fill it in        |
| `Service account file not found`         | Place `service_account.json` in `backend/` directory                       |
| `403 Forbidden` from Google Sheets       | Share the Google Sheet with the service account's `client_email`           |
| `CORS error` in browser console          | Add frontend origin to `ALLOWED_ORIGINS` in `.env`                         |
| `fetch` fails from `file://`            | Serve frontend with a local HTTP server or access via backend at `/`       |
| Sheet data fetch keeps failing           | Check `GOOGLE_SHEET_URL`; verify tab names match                           |
| Task creation fails                      | Ensure the DATA tab exists and has the expected columns                    |

---

## License

MIT — free to use and modify.
