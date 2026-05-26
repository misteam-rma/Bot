"""
State definitions for the LangGraph agent.
"""

from typing import List, TypedDict
from langchain_core.messages import BaseMessage
from pydantic import BaseModel


# ---------------------------------------------------------------------------
# Pydantic models used for intent classification (tool-calling)
# ---------------------------------------------------------------------------

class DatabaseQuery(BaseModel):
    """Call this when the user asks a question to fetch, count, sum, list, or search information, stats, status, or details from the finance sheets (e.g. pending tasks, money from market, queries, reports, banks, doers). This includes colloquial Hinglish queries like 'market se kitna paisa lena h', 'kiska kaam pending h', 'tasks done status', 'bank query list'."""
    pass


class Conversation(BaseModel):
    """Call this when the user is greeting (e.g., 'hi', 'hello'), thanking ('thanks', 'shukriya'), making small talk, or asking general knowledge questions unrelated to the spreadsheet database."""
    pass


class TaskCreation(BaseModel):
    """Call this ONLY when the user explicitly commands to create, add, record, assign, or schedule a new task (e.g., 'assign report upload to Rohan', 'create a task for Pulkit on Friday', 'add task to check sanction letter')."""
    pass


# ---------------------------------------------------------------------------
# TypedDicts
# ---------------------------------------------------------------------------

class Task(TypedDict):
    description: str
    timestamp: str
    planned_date: str
    department: str
    doer_name: str


class AgentState(TypedDict):
    question: str
    chat_history: List[BaseMessage]
    query: str
    result: str
    retries: int
    task_details: Task
    answer: str
    intent: str
