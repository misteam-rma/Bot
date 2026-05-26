"""
FastAPI application entry point.

Start the server:
    uvicorn app.main:app --reload --port 8000
"""

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi import Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from langchain_openai import ChatOpenAI

from .core.config import settings
from .sheets import get_spreadsheet
from .agent import build_agent
from .api.routes import router


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Build the agent once at startup and store it in app.state."""
    # Cerebras exposes an OpenAI-compatible API
    llm = ChatOpenAI(
        model=settings.LLM_MODEL,
        temperature=settings.LLM_TEMPERATURE,
        openai_api_key=settings.CEREBRAS_API_KEY,
        openai_api_base="https://api.cerebras.ai/v1",
        streaming=True,
    )
    # Warm-up: verify Google Sheet connection
    ss = get_spreadsheet()
    print(f"[SUCCESS] Connected to Google Sheet: {ss.title}")

    # Preload core tables in background to warm up SQLite cache
    def preload_cache():
        import time
        # Small delay to let the app start first
        time.sleep(1)
        print("[LOADING] Starting background preloading of core tables into SQLite database...")
        core_sheets = ["DB_Format", "DATA", "RAW DATA", "RAW DATA2", "Query_Master"]
        for sheet_name in core_sheets:
            try:
                from .sheets import ensure_table_loaded
                ensure_table_loaded(sheet_name)
            except Exception as e:
                print(f"[WARNING] Background preloading failed for tab '{sheet_name}': {e}")
        print("[SUCCESS] Background preloading of core tables completed.")

    import threading
    threading.Thread(target=preload_cache, daemon=True).start()

    app.state.agent = build_agent(llm)
    print("[SUCCESS] Botivate AI agent compiled and ready.")
    yield
    # (optional teardown here)


app = FastAPI(title="Botivate RAG Agent API", lifespan=lifespan)

ROOT_DIR = Path(__file__).resolve().parents[2]
FRONTEND_DIR = ROOT_DIR / "frontend"

app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")

# ---------------------------------------------------------------------------
# CORS
# ---------------------------------------------------------------------------
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
app.include_router(router)
@app.get("/")
async def serve_frontend():
    """Serve the frontend from the same origin."""
    return FileResponse(
        FRONTEND_DIR / "index.html",
        headers={"Cache-Control": "no-store"},
    )



@app.head("/")
async def status_check():
    """Health-check used by load-balancers / uptime monitors."""
    return Response(status_code=200)


@app.get("/health")
async def health():
    return {"status": "ok"}
