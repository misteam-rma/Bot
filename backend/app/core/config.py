"""
Central configuration loaded from environment variables / .env file.
"""

import os
from dotenv import load_dotenv

load_dotenv()


class Settings:
    # Google Sheets
    GOOGLE_SHEET_URL: str = os.getenv("GOOGLE_SHEET_URL", "")
    GOOGLE_SERVICE_ACCOUNT_FILE: str = os.getenv(
        "GOOGLE_SERVICE_ACCOUNT_FILE", "service_account.json"
    )

    # Cerebras LLM (OpenAI-compatible API)
    CEREBRAS_API_KEY: str = os.getenv("CEREBRAS_API_KEY", "")

    LLM_MODEL: str = os.getenv("LLM_MODEL", "llama3.1-8b")
    LLM_TEMPERATURE: float = float(os.getenv("LLM_TEMPERATURE", "0"))

    # CORS – comma-separated origins
    ALLOWED_ORIGINS: list[str] = os.getenv("ALLOWED_ORIGINS", "*").split(",")


settings = Settings()
