"""
Google Sheets client module.
Replaces the old SQLAlchemy / Supabase database layer.

Uses gspread + google-auth to authenticate via a service account
and provides helpers that the agent nodes call.
"""

import json
import re
import sqlite3
import threading
from pathlib import Path
from datetime import datetime

import gspread
from google.oauth2.service_account import Credentials

from .core.config import settings

# ---------------------------------------------------------------------------
# Module-level cache (thread-safe)
# ---------------------------------------------------------------------------
_client_lock = threading.RLock()
_cached_client: gspread.Client | None = None
_cached_spreadsheet: gspread.Spreadsheet | None = None

# Cache tab data with TTL
_tab_cache: dict = {}
_TAB_CACHE_TTL = 300  # 5 minutes

# In-memory SQLite Database connection (thread-safe, shared connection)
_sqlite_conn = sqlite3.connect(":memory:", check_same_thread=False)
_sqlite_lock = threading.Lock()

# Dict to track loaded SQLite tables: tab_name -> load_timestamp (float)
_loaded_tables: dict[str, float] = {}
# Locks per tab to prevent concurrent API fetches: tab_name -> Lock
_table_locks: dict[str, threading.Lock] = {}
_table_locks_lock = threading.Lock()



def _get_credentials() -> Credentials:
    """Load service-account credentials from JSON string or file."""
    scopes = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive.readonly",
    ]
    
    # 1. Try loading from env var containing the raw JSON content (extremely useful for Render/production deployment)
    import os
    raw_json = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON")
    if raw_json:
        try:
            info = json.loads(raw_json)
            return Credentials.from_service_account_info(info, scopes=scopes)
        except Exception as e:
            print(f"[ERROR] Failed to parse GOOGLE_SERVICE_ACCOUNT_JSON environment variable: {e}")

    # 2. Fall back to local file path
    sa_path = Path(settings.GOOGLE_SERVICE_ACCOUNT_FILE)
    if not sa_path.is_absolute():
        # Resolve relative to the backend/ directory
        sa_path = Path(__file__).resolve().parents[1] / sa_path
    if not sa_path.exists():
        raise FileNotFoundError(
            f"Service account credentials not found. Please set GOOGLE_SERVICE_ACCOUNT_JSON env var "
            f"or place service_account.json inside the backend/ directory."
        )
    return Credentials.from_service_account_file(str(sa_path), scopes=scopes)


def get_sheet_client() -> gspread.Client:
    """Return a cached authenticated gspread client."""
    global _cached_client
    with _client_lock:
        if _cached_client is None:
            creds = _get_credentials()
            _cached_client = gspread.authorize(creds)
        return _cached_client


def get_spreadsheet() -> gspread.Spreadsheet:
    """Open and cache the spreadsheet specified by GOOGLE_SHEET_URL."""
    global _cached_spreadsheet
    with _client_lock:
        if _cached_spreadsheet is None:
            client = get_sheet_client()
            # Extract spreadsheet ID from the URL
            sheet_url = settings.GOOGLE_SHEET_URL
            match = re.search(r"/spreadsheets/d/([a-zA-Z0-9-_]+)", sheet_url)
            if match:
                sheet_id = match.group(1)
                _cached_spreadsheet = client.open_by_key(sheet_id)
            else:
                raise ValueError(
                    f"Could not extract spreadsheet ID from URL: {sheet_url}"
                )
        return _cached_spreadsheet


# ---------------------------------------------------------------------------
# Public helpers
# ---------------------------------------------------------------------------

def get_all_tab_names() -> list[str]:
    """Return a list of all worksheet/tab titles."""
    ss = get_spreadsheet()
    return [ws.title for ws in ss.worksheets()]


def get_tab_headers(tab_name: str) -> list[str]:
    """Return the header row of the given tab."""
    ss = get_spreadsheet()
    ws = ss.worksheet(tab_name)
    headers = ws.row_values(1)
    return [h for h in headers if h]  # filter out empty headers


def read_tab(tab_name: str, limit: int | None = None) -> list[dict]:
    """
    Read all rows from a tab and return them as a list of dicts.
    Uses a short TTL cache to avoid hammering the API.
    """
    now = datetime.now().timestamp()
    cache_key = f"{tab_name}:{limit}"

    if cache_key in _tab_cache:
        cached_time, cached_data = _tab_cache[cache_key]
        if now - cached_time < _TAB_CACHE_TTL:
            return cached_data

    ss = get_spreadsheet()
    ws = ss.worksheet(tab_name)
    all_records = ws.get_all_records(expected_headers=[])

    if limit and len(all_records) > limit:
        all_records = all_records[:limit]

    _tab_cache[cache_key] = (now, all_records)
    return all_records


def search_tab(
    tab_name: str,
    filters: dict | None = None,
    columns: list[str] | None = None,
    limit: int = 100,
) -> list[dict]:
    """
    Read a tab, apply optional filters (case-insensitive substring match),
    select specific columns, and limit results.
    """
    rows = read_tab(tab_name)

    # Apply filters
    if filters:
        filtered = []
        for row in rows:
            match = True
            for col, val in filters.items():
                cell_value = str(row.get(col, "")).strip().lower()
                filter_value = str(val).strip().lower()
                if filter_value not in cell_value:
                    match = False
                    break
            if match:
                filtered.append(row)
        rows = filtered

    # Limit
    if len(rows) > limit:
        rows = rows[:limit]

    # Select columns
    if columns:
        rows = [{c: row.get(c, "") for c in columns} for row in rows]

    return rows


def append_row(tab_name: str, row_data: dict) -> bool:
    """Append a new row to the specified tab. Returns True on success."""
    ss = get_spreadsheet()
    ws = ss.worksheet(tab_name)
    headers = ws.row_values(1)

    # Build the row in header order
    row_values = []
    for h in headers:
        row_values.append(str(row_data.get(h, "")))

    ws.append_row(row_values, value_input_option="USER_ENTERED")

    # Invalidate cache for this tab
    keys_to_remove = [k for k in _tab_cache if k.startswith(f"{tab_name}:")]
    for k in keys_to_remove:
        del _tab_cache[k]

    # Invalidate SQLite cache for this tab
    with _sqlite_lock:
        if tab_name in _loaded_tables:
            del _loaded_tables[tab_name]

    return True


TAB_DESCRIPTIONS = {
    "RAW DATA": "Master intake of all loan proposals — client info, project details, team assignments, loan amounts (TL, CC, BG, LC, OD, LAP)",
    "RAW DATA2": "Simplified loan request data — client, bank, branch, relationship manager, loan amount",
    "DB_Format": "MAIN TASK DATABASE — each row is a workflow task per client project with status (Done/Not Done), doer assignments, planned dates, team leaders. This is the primary tab for task/status queries.",
    "DATA": "Step execution log — records each workflow step completed per project with timestamps",
    "Form responses 10": "Form responses for task step completions with remarks",
    "Report Upload Form": "Tracks uploaded reports (Search, Valuation, TEV, DDR, Sanction Letter) with Google Drive links",
    "RUF Help Sheet": "Index of latest report document links per client code",
    "Sanction Letter": "Sanction letters issued per client-bank combination with Drive links",
    "Query_Master": "Master view of all loan queries — client, project, bank, query/reply dates, document links",
    "Form_Record_Responses": "Query records submitted — when queries were raised and uploaded files",
    "Form_Reply_Responses": "Query reply tracking — when replies were sent and reply files",
    "Doer Emails": "Reference mapping: step name → doer email → doer name",
    "BOT_LOGS": "Bot activity logs",
    "NEW DASH": "Dashboard: ongoing projects summary with completion % per step per team leader",
    "NEW DASH BANK": "Dashboard: same as NEW DASH but organized by bank/branch",
    "Post sanction": "Dashboard: post-sanction projects — documentation, pre-disbursement, disbursement status",
    "Completed Dash": "Dashboard: fully completed projects",
    "Drop Dash": "Dashboard: dropped/cancelled projects",
    "FMS1": "Finance Management Sheet 1 — Steps 1-8 of loan workflow lifecycle",
    "FMS2": "Finance Management Sheet 2 — Steps 9-19 of loan workflow lifecycle",
    "FMS3": "Detailed sub-step tracking for Steps 1-8",
    "FMS4": "Detailed sub-step tracking for Steps 9-18",
    "Steps": "Sequential list of 19 finance workflow step names",
    "StepMatrix": "Reference: step number → description mapping",
    "Steps Directory": "Directory of all 45 checklist steps with execution methods and codes",
    "TeamMatrix": "Team directory: 4 team leaders with emails and mobile numbers",
    "CODE MASTER": "Master lookup: client job code → client name",
    "TEAM MEMBER": "Responsibility Assignment Matrix — maps each team member to their assigned steps",
    "HELP_SHEET": "Reference sheet mapping step names across FMS sheets + client-bank-project register",
    "CLIENT DATA": "Client loan projects with bank, RM, project, and step mappings",
    "Status Update": "Daily status log of all project updates and changes",
    "Bank & Email ID": "Directory of bank names and team member contact info",
    "Mail Log": "Log of all emails sent/skipped/errored",
    "Dash Help Sheet - DND": "Dashboard helper — client project status lookup (DONE, DROP, Post Sanction)",
    "WHATSAPP_USERS": "WhatsApp user registry (template)",
    "Client Docs Index": "Index of client-specific Google Docs",
    "Agrasen Group": "Dashboard: Agrasen Group company projects",
    "Holidays": "Holiday dates (currently empty)",
    "Setup": "Setup instructions tab",
    "Manualy Status Dash": "Manual status update dashboard",
    "Status Dash": "Current day status changes dashboard",
    "NEW DASH for pc": "Detailed PC dashboard with sub-step granularity",
}


def _get_tab_lock(tab_name: str) -> threading.Lock:
    with _table_locks_lock:
        if tab_name not in _table_locks:
            _table_locks[tab_name] = threading.Lock()
        return _table_locks[tab_name]


def _get_all_sheet_tabs() -> list[str]:
    """Get all tab names, prioritizing local schema file for performance."""
    schema_path = Path(__file__).resolve().parents[2] / "sheet_schema.json"
    if schema_path.exists():
        try:
            with open(schema_path, "r", encoding="utf-8") as f:
                schema_data = json.load(f)
            return [tab.get("title") for tab in schema_data.get("tabs", [])]
        except Exception:
            pass
    try:
        return get_all_tab_names()
    except Exception:
        return []


def translate_pg_to_sqlite(sql: str) -> str:
    """Translate standard Postgres SQL syntax to SQLite syntax."""
    # 1. Replace ILIKE with LIKE
    sql = re.sub(r'\bILIKE\b', 'LIKE', sql, flags=re.IGNORECASE)
    # 2. Remove Postgres casts like ::text or ::integer
    sql = re.sub(r'::\w+', '', sql)
    # 3. Replace NOW() or CURRENT_TIMESTAMP/CURRENT_DATE
    sql = re.sub(r'\bNOW\(\)', "datetime('now')", sql, flags=re.IGNORECASE)
    sql = re.sub(r'\bCURRENT_TIMESTAMP\b', "datetime('now')", sql, flags=re.IGNORECASE)
    sql = re.sub(r'\bCURRENT_DATE\b', "date('now')", sql, flags=re.IGNORECASE)
    return sql


def get_referenced_tables(sql_query: str) -> list[str]:
    """Find all Google Sheet tab names referenced in the SQL query."""
    all_tabs = _get_all_sheet_tabs()
    referenced = []
    normalized_sql = sql_query.lower()
    for tab in sorted(all_tabs, key=len, reverse=True):
        tab_lower = tab.lower()
        pattern = r'\b' + re.escape(tab_lower) + r'\b|"' + re.escape(tab_lower) + r'"'
        if re.search(pattern, normalized_sql):
            referenced.append(tab)
            normalized_sql = re.sub(pattern, " ", normalized_sql)
    return referenced


def _clean_numeric_value(val):
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return val
    s = str(val).strip()
    if not s:
        return None
    clean_s = s.replace(",", "")
    if clean_s.startswith(("₹", "$", "Rs.", "Rs")):
        clean_s = re.sub(r'^[^\d.-]+', '', clean_s)
    try:
        if "." in clean_s:
            return float(clean_s)
        else:
            return int(clean_s)
    except ValueError:
        pass
    return s


def ensure_table_loaded(tab_name: str, force_reload: bool = False) -> None:
    """Ensure the given sheet tab is loaded into the in-memory SQLite database and fresh."""
    now = datetime.now().timestamp()
    if not force_reload and tab_name in _loaded_tables:
        if now - _loaded_tables[tab_name] < _TAB_CACHE_TTL:
            return

    tab_lock = _get_tab_lock(tab_name)
    with tab_lock:
        if not force_reload and tab_name in _loaded_tables:
            if now - _loaded_tables[tab_name] < _TAB_CACHE_TTL:
                return

        print(f"[LOADING] Loading tab '{tab_name}' from Google Sheets into SQLite cache...")
        try:
            headers = get_tab_headers(tab_name)
            rows = read_tab(tab_name)
            valid_headers = [h for h in headers if h and str(h).strip()]
            if not valid_headers:
                print(f"[WARNING] No valid headers found in tab '{tab_name}'. Skipping SQLite load.")
                return

            with _sqlite_lock:
                cursor = _sqlite_conn.cursor()
                escaped_tab_name = f'"{tab_name}"'
                cursor.execute(f"DROP TABLE IF EXISTS {escaped_tab_name}")
                columns_def = ", ".join([f'"{h}" TEXT' for h in valid_headers])
                cursor.execute(f"CREATE TABLE {escaped_tab_name} ({columns_def})")
                if rows:
                    placeholders = ", ".join(["?"] * len(valid_headers))
                    col_names = ", ".join([f'"{h}"' for h in valid_headers])
                    insert_query = f"INSERT INTO {escaped_tab_name} ({col_names}) VALUES ({placeholders})"
                    data_tuples = []
                    for r in rows:
                        tup = []
                        for h in valid_headers:
                            val = r.get(h, "")
                            tup.append(_clean_numeric_value(val))
                        data_tuples.append(tuple(tup))
                    cursor.executemany(insert_query, data_tuples)
                _sqlite_conn.commit()

            _loaded_tables[tab_name] = datetime.now().timestamp()
            print(f"[SUCCESS] Loaded {len(rows)} rows into SQLite table '{tab_name}'")
        except Exception as e:
            print(f"[ERROR] Error loading tab '{tab_name}' into SQLite: {e}")
            raise e


def execute_sql(sql_query: str) -> list[dict]:
    """Ensure referenced sheet tabs are loaded, translate PG SQL to SQLite, execute query, and return list of dicts."""
    referenced = get_referenced_tables(sql_query)
    print(f"SQL References: {referenced}")
    for tab in referenced:
        ensure_table_loaded(tab)
    sqlite_query = translate_pg_to_sqlite(sql_query)
    print(f"Executing SQLite Query: {sqlite_query}")
    with _sqlite_lock:
        cursor = _sqlite_conn.cursor()
        cursor.execute(sqlite_query)
        if cursor.description is None:
            _sqlite_conn.commit()
            return []
        columns = [desc[0] for desc in cursor.description]
        results = []
        for row in cursor.fetchall():
            results.append(dict(zip(columns, row)))
        return results


def get_sqlite_schema_info() -> str:
    """Generate SQLite CREATE TABLE SQL definitions for the LLM schema context from sheet_schema.json."""
    schema_path = Path(__file__).resolve().parents[2] / "sheet_schema.json"
    if schema_path.exists():
        try:
            with open(schema_path, "r", encoding="utf-8") as f:
                schema_data = json.load(f)
            lines = []
            for tab in schema_data.get("tabs", []):
                title = tab.get("title")
                headers = tab.get("headers", [])
                valid_headers = [h for h in headers if h and str(h).strip()]
                if not valid_headers:
                    continue
                desc = TAB_DESCRIPTIONS.get(title, "")
                comment = f"-- {title}"
                if desc:
                    comment += f": {desc}"
                columns_def = ", ".join([f'"{h}" TEXT' for h in valid_headers])
                lines.append(f'{comment}\nCREATE TABLE "{title}" (\n  {columns_def}\n);')
            return "\n\n".join(lines)
        except Exception as e:
            print(f"[WARNING] Error reading sheet_schema.json in schema info: {e}")
    return get_schema_summary()


def get_schema_summary() -> str:
    """
    Build a text summary of all tabs and their columns for the LLM prompt.
    This tells the LLM what data is available and where to find it.
    """
    # Group tabs by category for the LLM
    tab_descriptions = TAB_DESCRIPTIONS

    # Try to load from sheet_schema.json first for instant startup
    schema_path = Path(__file__).resolve().parents[2] / "sheet_schema.json"
    if schema_path.exists():
        try:
            with open(schema_path, "r", encoding="utf-8") as f:
                schema_data = json.load(f)
            
            lines = [f"Spreadsheet: {schema_data.get('spreadsheet_title', 'New Finance FMS Sheet WhatsAppFMSBot')}\n"]
            for tab in schema_data.get("tabs", []):
                title = tab.get("title")
                headers = tab.get("headers", [])
                row_count = tab.get("row_count", 0)
                
                desc = tab_descriptions.get(title, "")
                header_str = ", ".join(headers[:15])  # limit headers shown
                if len(headers) > 15:
                    header_str += f", ... (+{len(headers) - 15} more)"

                line = f"- **{title}**"
                if desc:
                    line += f": {desc}"
                line += f"\n  Columns: [{header_str}]"
                if row_count > 0:
                    line += f" | ~{row_count} rows"
                lines.append(line)
            print("[SUCCESS] Loaded sheet schema from sheet_schema.json")
            return "\n".join(lines)
        except Exception as e:
            print(f"[WARNING] Error reading sheet_schema.json: {e}. Falling back to live API.")

    # Fallback to live API (optimized to be fast and avoid rate limits)
    try:
        ss = get_spreadsheet()
        lines = [f"Spreadsheet: {ss.title}\n"]
        core_sheets = {"DB_Format", "DATA", "RAW DATA", "RAW DATA2", "Query_Master", "Report Upload Form", "Sanction Letter"}
        for ws in ss.worksheets():
            title = ws.title
            try:
                if title in core_sheets:
                    headers = ws.row_values(1)
                    headers = [h for h in headers if h.strip()]
                else:
                    headers = ["(Columns omitted for performance)"]
            except Exception:
                headers = []

            desc = tab_descriptions.get(title, "")
            row_count = ws.row_count
            header_str = ", ".join(headers[:15])
            if len(headers) > 15:
                header_str += f", ... (+{len(headers) - 15} more)"

            line = f"- **{title}**"
            if desc:
                line += f": {desc}"
            line += f"\n  Columns: [{header_str}]"
            if row_count > 1:
                line += f" | ~{row_count} rows"
            lines.append(line)
        return "\n".join(lines)
    except Exception as e:
        print(f"[WARNING] Live fallback failed: {e}")
        return "Schema not available."


# ---------------------------------------------------------------------------
# Module-level init: validate config on import
# ---------------------------------------------------------------------------
if not settings.GOOGLE_SHEET_URL:
    raise ValueError(
        "GOOGLE_SHEET_URL is not set. "
        "Please add it to your .env file or environment variables."
    )
