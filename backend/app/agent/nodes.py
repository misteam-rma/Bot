"""
LangGraph node functions.
Each function receives AgentState and returns a partial state update dict.

All data comes from Google Sheets via the sheets module.
LLM is Cerebras (llama3.1-8b) accessed through the OpenAI-compatible API.
"""

import json
import threading
from datetime import datetime, timezone

from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
try:
    # LangChain < 0.2
    from langchain.agents import AgentExecutor, create_tool_calling_agent
except ImportError:
    # LangChain >= 0.2 moved AgentExecutor
    from langchain.agents.agent import AgentExecutor
    from langchain.agents import create_tool_calling_agent

from .state import AgentState, DatabaseQuery, Conversation, TaskCreation
from .tools import get_current_datetime, get_datetime_from_query
from ..core.config import settings
from .. import sheets as sheets_module

# Global single-slot callbacks for the active streaming request.
# Set by routes.py before agent.invoke(); cleared in the finally block.
# Works regardless of which thread LangGraph calls nodes from.
_current_stream: dict = {"token": None, "status": None}
_current_stream_lock = threading.Lock()


def _get_token_cb():
    """Return the active put_token callback, or None."""
    with _current_stream_lock:
        return _current_stream["token"]


def _send_status(msg: str) -> None:
    with _current_stream_lock:
        cb = _current_stream["status"]
    print(f"[STATUS] {msg!r}  callback_set={cb is not None}")
    if cb:
        cb(msg)


# These are injected at graph-build time via build_nodes()
_llm = None
# Schema summary is cached after first build
_schema_summary: str = ""


def build_nodes(llm):
    """Inject shared resources before the graph is compiled."""
    global _llm, _schema_summary
    _llm = llm
    # Pre-build the schema summary so the LLM knows what tabs are available
    try:
        _schema_summary = sheets_module.get_sqlite_schema_info()
        print(f"✅  SQLite schema generated ({len(_schema_summary)} chars)")
    except Exception as e:
        print(f"⚠️  Could not load sheet schema: {e}")
        _schema_summary = "Schema not available."


# ---------------------------------------------------------------------------
# Nodes
# ---------------------------------------------------------------------------

def classify_intent_node(state: AgentState):
    """Classifies the user's question by forcing the LLM to call a specific tool."""
    _send_status("Analysing your question...")
    print("--- Classifying Intent (with Function Calling) ---")
    prompt = ChatPromptTemplate.from_messages(
        [
            (
                "system",
                "You are an intent classifier for a Finance Management System.\n"
                "The system tracks loan projects, tasks, bank queries, and reports in Google Sheets.\n\n"
                "CRITICAL CLASSIFICATION RULES:\n"
                "1. Call 'DatabaseQuery' if the user asks any question about money, loan totals, client status, query details, pending tasks, or data inside the spreadsheet. This includes colloquial Hinglish queries like:\n"
                "   - 'market se kitna paisa lena h ?' -> DatabaseQuery\n"
                "   - 'total loan kitna h' -> DatabaseQuery\n"
                "   - 'kiska kiska kaam pending h' -> DatabaseQuery\n"
                "   - 'done tasks list' or 'tasks status' -> DatabaseQuery\n"
                "2. Call 'Conversation' ONLY for greetings ('hi', 'hello', 'good evening'), greetings fallback, general chitchat, thank yous, or generic help.\n"
                "3. Call 'TaskCreation' ONLY when the user is giving a direct instruction to create, schedule, add, or assign a new task (e.g. 'Rohan ko task assign karo', 'create a task for Pulkit on Friday').",
            ),
            MessagesPlaceholder(variable_name="chat_history"),
            ("human", "{question}"),
        ]
    )
    tools = [DatabaseQuery, Conversation, TaskCreation]
    llm_with_tools = _llm.bind_tools(tools)
    runnable = prompt | llm_with_tools
    ai_message = runnable.invoke(
        {
            "question": state["question"],
            "chat_history": state.get("chat_history", []),
        }
    )
    intent = (
        "Conversation"
        if not ai_message.tool_calls
        else ai_message.tool_calls[0]["name"]
    )
    print(f"Intent: {intent}")
    return {"intent": intent}


def handle_conversation_node(state: AgentState):
    """Creates natural conversation with the user."""
    _send_status("Thinking...")
    print("--- Handling Conversation ---")
    prompt = ChatPromptTemplate.from_messages(
        [
            (
                "system",
                "You are a friendly assistant for a Finance Management System. "
                "Reply to the user politely with a short relevant response. "
                "Reply in English or Hindi based on user's question. "
                "All currencies are in Rupees unless mentioned otherwise. "
                "Greet user according to current time when needed (Good Morning, Good Evening, etc). "
                "Don't just greet on every response. Show the units when needed. "
                "If the user asks for examples of queries, what they can ask, or how to use the system, "
                "provide a helpful list of natural language questions they can ask (e.g. asking for pending tasks, "
                "loan details in raw data, or query master records) and never return raw JSON/code snippets.",
            ),
            MessagesPlaceholder(variable_name="chat_history"),
            ("human", "{question}"),
            MessagesPlaceholder(variable_name="agent_scratchpad"),
        ]
    )
    tools = [get_current_datetime]
    agent_runnable = create_tool_calling_agent(_llm, tools, prompt)
    agent_executor = AgentExecutor(agent=agent_runnable, tools=tools, verbose=True)
    result = agent_executor.invoke(
        {"question": state["question"], "chat_history": state.get("chat_history", [])}
    )
    print(f"Final Answer: {result['output']}")
    return {"answer": result["output"]}


def analyze_query_node(state: AgentState):
    """Handles task creation from user."""
    _send_status("Understanding task details...")
    task = state.get("task_details", {})

    system_prompt = """Your job is to analyze user's queries, and extract the information for creating a task and return a json with following keys.

    description (required): The description of the task that is to be extracted from conversation. It should be short
    timestamp (optional, default: current_date): Use the `get_current_datetime` tool when user doesn't want to mention any timestamp, or wants to use current timestamp, like saying "aaj" or "now". Or use `get_datetime_from_query` when user provides a date time in natural language.
    planned_date (required): Use the `get_current_datetime` tool when user wants to use current timestamp. Or use `get_datetime_from_query` when user provides a date time in natural language. 
    department (optional, default: Not Provided): The department that needs to respond, extracted from converstation.
    doer_name (required): The person who should do the task (assignee).

    The current state of user task creation is,
    description: {description}
    timestamp: {timestamp}
    planned_date: {planned_date}
    department: {department}
    doer_name: {doer_name}

    ----
    **IMPORTANT:** Do not use default values until you are sure that user won't provide any other data based on conversation. Once the user provides some sort of confirmation, set the values to there default if empty.
    **IMPORTANT:** If a field is empty at the current point, dont add it to the JSON.
    **IMPORTANT:** Without context, do not assume `planned_date` and `timestamp`.
    **IMPORTANT:** Don't use any tool, until not required.
    ---

    When user ask to create a task, no data is provided. So just return open and closed curly braces

    ---
    Here is a list of valid queries for date parser in
    "tomorrow"
    "next week"
    "in 6 days"
    "next Monday"
    "on Friday"
    "2 weeks from now"
    "by the end of this month"
    "next year"
    "October 29, 2025"
    "in 3 hours"

    Use these to alter the user's date related queries and give in english.
    ---
    """

    prompt = ChatPromptTemplate.from_messages(
        [
            ("system", system_prompt),
            MessagesPlaceholder(variable_name="chat_history"),
            ("human", "{question}"),
            MessagesPlaceholder(variable_name="agent_scratchpad"),
        ]
    )
    tools = [get_current_datetime, get_datetime_from_query]
    agent_runnable = create_tool_calling_agent(_llm, tools, prompt)
    agent_executor = AgentExecutor(agent=agent_runnable, tools=tools, verbose=True)
    result = agent_executor.invoke(
        {
            "question": state["question"],
            "chat_history": state.get("chat_history", []),
            "description": task.get("description", ""),
            "timestamp": task.get("timestamp", ""),
            "planned_date": task.get("planned_date", ""),
            "department": task.get("department", ""),
            "doer_name": task.get("doer_name", ""),
        }
    )

    try:
        extracted = json.loads(
            result["output"].strip().replace("```json", "").replace("```", "")
        )
    except Exception:
        extracted = {
            "description": None,
            "planned_date": None,
            "department": None,
            "timestamp": None,
            "doer_name": None,
        }

    print("Extracted Task Details:", extracted)
    return {"task_details": extracted}


def ask_followup_node(state: AgentState):
    """Asks user follow-up based on current state."""
    _send_status("Preparing follow-up question...")
    task = state["task_details"]
    description = task.get("description")
    timestamp = task.get("timestamp")
    planned_date = task.get("planned_date")
    department = task.get("department")
    doer_name = task.get("doer_name")

    def _try_fmt(iso_str, fmt):
        if not iso_str:
            return ""
        try:
            return datetime.fromisoformat(iso_str).strftime(fmt)
        except (ValueError, TypeError):
            return iso_str  # fall back to raw string if unparseable

    timestamp_display = _try_fmt(timestamp, '%d-%m-%Y %I:%M %p')
    planned_date_display = _try_fmt(planned_date, '%d-%m-%Y')

    state_lines = []
    if description:
        state_lines.append(f"**Task Description:** {description}")
    if department:
        state_lines.append(f"**Department to Respond:** {department}")
    if doer_name:
        state_lines.append(f"**Assigned To:** {doer_name}")
    if timestamp_display:
        state_lines.append(f"**Timestamp:** {timestamp_display}")
    if planned_date_display:
        state_lines.append(f"**Planned Date:** {planned_date_display}")

    current_state_instruction = ""
    if state_lines:
        current_state_instruction = (
            "After your follow-up question, append the following EXACTLY (do not modify it):\n\n"
            "### **Current State:**\n"
            + "\n".join(state_lines)
        )

    system_prompt = """
    Based on the current state of the task, ask user a follow up question. Keep it short.

    The current state of user task creation is,
    description: {description} - Description of task
    timestamp: {timestamp} - When the task was created
    planned_date: {planned_date} - Supposed Planned date
    department: {department} - Department to Respond
    doer_name: {doer_name} - Person who will do the task

    The follow up question should be about one of these fields, and nothing else.
    if a field is filled don't ask about it.
    You can only ask follow up questions.

    -> Use Hinglish or English, on the basis of User query.
    -> Always ask a question about the next about whats left to be filled. Based on the provided details.
    -> Clearly mention what field the question is about.

    ---
    Use below format to ask for timestamp, change the words according to context.
    - Do you want to set a different timestamp or should I set to current time?

    {current_state_instruction}
    """

    prompt = ChatPromptTemplate.from_messages(
        [
            ("system", system_prompt),
            MessagesPlaceholder(variable_name="chat_history"),
            ("human", "{question}"),
        ]
    )
    runnable = prompt | _llm
    invoke_kwargs = {
        "question": state["question"],
        "chat_history": state.get("chat_history", []),
        "description": description or "",
        "timestamp": timestamp or "",
        "planned_date": planned_date or "",
        "department": department or "",
        "doer_name": doer_name or "",
        "current_state_instruction": current_state_instruction,
    }
    put_token = _get_token_cb()
    if put_token:
        followup = ""
        for chunk in runnable.stream(invoke_kwargs):
            token = chunk.content
            if token:
                put_token(token)
                followup += token
    else:
        followup = runnable.invoke(invoke_kwargs).content
    print(f"Follow Up: {followup}")
    return {"answer": followup}


def create_task_node(state: AgentState):
    """Creates the task by appending a row to the DATA tab in Google Sheets."""
    _send_status("Creating task in Google Sheets...")

    task_details = state["task_details"].copy()

    now = datetime.now(timezone.utc)
    row_data = {
        "Timestamp": task_details.get("timestamp") or now.strftime("%d/%m/%Y %H:%M:%S"),
        "Unique Key1": task_details.get("department", "AI-TASK"),
        "Step Code": task_details.get("description", ""),
        "Bank & Branch": "-",
        "PLANNED": task_details.get("planned_date", ""),
        "FINAL DOER": task_details.get("doer_name", ""),
    }

    try:
        print("--- Appending row to Google Sheet (DATA tab) ---")
        print(f"--- Row data: {row_data} ---")

        sheets_module.append_row("DATA", row_data)

        planned = task_details.get("planned_date", "Not set")
        answer = (
            f"Task Created Successfully! ✅\n\n"
            f"**Task:** {task_details.get('description', 'N/A')}\n"
            f"**Assigned To:** {task_details.get('doer_name', 'N/A')}\n"
            f"**Planned Date:** {planned}"
        )
    except Exception as e:
        print(f"Google Sheets Error: {e}")
        answer = f"I'm sorry, I tried to create the task but failed. Error: {e}"

    return {"answer": answer, "task_details": {}}


def generate_query_node(state: AgentState):
    """Takes the user's question, generates a SQL query, and adds it to the state."""
    retries = state.get("retries") or 0
    _send_status("Retrying SQL query..." if retries > 0 else "Writing SQL query...")
    print("--- Generating SQL Query ---")

    system_prompt = """You are an AI expert in writing SQL queries.
    Given a user question and conversation history, create a syntactically correct SQLite query.
    The query should fulfill the user's query.
    The query should work on the given schema.
    {schema}

    --- Querying Rules ---
    1.  **SINGLE RESULT SET:** Always return all data in ONE query. Never write multiple separate SELECT statements.
    2.  Use double quotes for table or column names if they contain spaces or are reserved keywords, e.g. "DB_Format" or "Client Code" or "Planned Date".
    3.  **CASE INSENSITIVITY**: When matching text values in WHERE clauses, use the LIKE operator for case-insensitive matching.
    4.  You can use functions like SUM, COUNT, AVG, MIN, MAX to aggregate data.
    5.  For task status in DB_Format table:
        - "ValidStatus" column contains status values: 'Done' (Completed) or 'Not Done' (Pending).
        - For pending tasks, filter: "ValidStatus" = 'Not Done'
        - For completed tasks, filter: "ValidStatus" = 'Done'
    6.  For queries asking about a client by name, use: "Client Name" LIKE '%Name%' or "Client Code" LIKE '%Code%'.
    7.  Always wrap column and table names in double quotes, e.g., SELECT "Client Code", "Doer Name" FROM "DB_Format".
    8.  **HINGLISH FINANCIAL TRANSLATIONS**:
        - "market se kitna paisa lena h ?" or "market payment due" refers to the sum of the loan amounts from the database. Generate a query to compute: `SELECT SUM("Total Loan Amount") as total FROM "RAW DATA2"` or similar.
    9.  **CONCISE COLUMNS**: Do not select too many columns (10+ columns) in lists. Select only the 3 to 5 most important columns (e.g. "Query ID", "Client Name", "Name of Bank", "Amount of Loan", "Date of Query Record") so that the output fits perfectly in a small chat UI.
    
    {error_context}
    
    IMPORTANT: Only return the SQL query. Do not add any other text, explanation, or code fences (no ```sql or ```).
    """

    result_text = state.get("result") or ""
    error_context = ""
    if "Error:" in result_text:
        error_context = f"\n--- The previous query you wrote failed with this error: {result_text}\nPlease check column/table names and write a corrected query. ---"

    prompt = ChatPromptTemplate.from_messages(
        [
            ("system", system_prompt),
            MessagesPlaceholder(variable_name="chat_history"),
            ("human", "{question}"),
        ]
    )
    runnable = prompt | _llm
    raw_query = runnable.invoke(
        {
            "question": state["question"],
            "chat_history": state.get("chat_history", []),
            "schema": _schema_summary,
            "error_context": error_context,
        }
    ).content
    
    # Clean output
    sql_query = raw_query.strip().replace("```sql", "").replace("```", "").strip()
    print(f"Generated Query: {sql_query}")
    return {"query": sql_query, "retries": int(retries) + 1}


def execute_query_node(state: AgentState):
    """Executes the SQL query on Google Sheets cache and returns the result."""
    _send_status("Executing SQL query...")
    print("--- Executing SQL Query ---")
    query = state["query"]
    try:
        rows = sheets_module.execute_sql(query)
        if not rows:
            result = "No data found for this query."
        else:
            result = json.dumps(rows, ensure_ascii=False, default=str)
        print(f"SQL execution returned {len(rows)} rows.")
    except Exception as e:
        print(f"SQL execution error: {e}")
        result = f"Error: {e}"
        
    return {"result": result}


def summarize_result_node(state: AgentState):
    """Takes the query result and creates a natural language answer."""
    system_prompt = """
    You are a helpful AI assistant for a Finance Management System.
    Your job is to answer the user's question in a concise, highly readable manner based on the database result provided.
    Only reply in English or Hindi/Hinglish based on user's question.
    Do not give any technical clarification about SQL or how you got the result.
    Show data points in a readable format.
    All currencies are in Rupees (Crores) unless mentioned otherwise. Show the relevant units (e.g. Crs) wherever possible.
    Keep the large numbers in human readable format, and use the Indian numbering system (lakhs, crores) and commas.
    
    --- STRICT FORMATTING RULES ---
    1. **MARKDOWN TABLES REQUIREMENT**: If the database result contains multiple rows, you MUST format them as a valid, clean Markdown table.
       - You MUST use pipe separators and alignment rows, for example:
         | Query ID | Client Name | Bank Name | Amount |
         | --- | --- | --- | --- |
         | Q0001 | Om Sponge | Bank of Baroda | **48** Crs |
       - NEVER dump space-separated text lines or collapse everything into a single paragraph. A collapsed or unaligned table is completely unacceptable!
    2. **COLUMN SELECTION**: Never show more than 4 or 5 columns in your table. Select only the most relevant fields so the table fits beautifully inside the chat window without overflowing or wrapping.
    3. **ROW LIMIT**: Never show more than 15 rows of data. If there are more rows, show the top 15 and write a concise note saying how many more are available.
    4. **STRUCTURE**:
       - Title / Heading
       - The Markdown Table (concise columns, bold numbers)
       - The summary & bite-sized insights (bolding the key statistics and highlights).
    """

    _send_status("Preparing answer...")
    print("--- Summarizing Result ---")
    prompt = ChatPromptTemplate.from_messages(
        [
            ("system", system_prompt),
            (
                "human",
                """Based on the user's question: "{question}"
        The following SQL query was generated: "{query}"
        And here is the result from the database: "{result}"
        Please provide a clear, natural language answer.
        """,
            ),
        ]
    )
    runnable = prompt | _llm
    invoke_kwargs = {
        "question": state["question"],
        "query": state.get("query", ""),
        "result": state["result"],
    }
    put_token = _get_token_cb()
    if put_token:
        answer = ""
        for chunk in runnable.stream(invoke_kwargs):
            token = chunk.content
            if token:
                put_token(token)
                answer += token
    else:
        answer = runnable.invoke(invoke_kwargs).content
    print(f"Final Answer: {answer}")
    return {"answer": answer}


def handle_error_node(state: AgentState):
    """Handles cases where the agent gives up after multiple retries."""
    _send_status("Having trouble, preparing response...")
    print("--- Agent failed after multiple retries ---")
    error_prompt = ChatPromptTemplate.from_messages(
        [
            (
                "system",
                "You are a helpful AI assistant for a Finance Management System backed by Google Sheets. "
                "The data fetch failed multiple times. Just say to the user that you couldn't find the answer. "
                "Return small easy to read with markup response. "
                "All currencies are in Rupees unless mentioned otherwise.",
            ),
            (
                "human",
                """The user asked: "{question}"
        Your last attempted SQL query was: "{query}"
        It failed with the error: "{error}"
        Please provide a clear, natural language response apologizing for the failure and offering advice.""",
            ),
        ]
    )
    runnable = error_prompt | _llm
    invoke_kwargs = {
        "question": state["question"],
        "query": state.get("query", ""),
        "error": state.get("result", "Unknown error"),
    }
    put_token = _get_token_cb()
    if put_token:
        answer = ""
        for chunk in runnable.stream(invoke_kwargs):
            token = chunk.content
            if token:
                put_token(token)
                answer += token
    else:
        answer = runnable.invoke(invoke_kwargs).content
    print(f"Final Answer: {answer}")
    return {"answer": answer}
