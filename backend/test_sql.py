import sys
from pathlib import Path

# Add backend/ to python path
backend_path = Path(__file__).resolve().parent
sys.path.append(str(backend_path))

from app.sheets import execute_sql, get_sqlite_schema_info, ensure_table_loaded

def run_tests():
    print("--- Getting Schema Info ---")
    schema = get_sqlite_schema_info()
    print(f"Generated Schema Info (first 500 chars):\n{schema[:500]}...\n")
    
    print("--- Ensuring DB_Format is loaded ---")
    ensure_table_loaded("DB_Format")
    
    print("--- Running Test Query 1: COUNT pending tasks ---")
    query1 = 'SELECT COUNT(*) as cnt FROM "DB_Format" WHERE "ValidStatus" = \'Not Done\''
    res1 = execute_sql(query1)
    print(f"Result 1: {res1}")
    
    print("--- Running Test Query 2: GROUP BY doers for pending tasks ---")
    query2 = 'SELECT "Doer Name", COUNT(*) as cnt FROM "DB_Format" WHERE "ValidStatus" = \'Not Done\' GROUP BY "Doer Name" ORDER BY cnt DESC LIMIT 5'
    res2 = execute_sql(query2)
    print("Result 2:")
    for row in res2:
        print(f"  {row.get('Doer Name')}: {row.get('cnt')}")
        
    print("--- Running Test Query 3: sum of Total Loan Amount from RAW DATA2 ---")
    query3 = 'SELECT SUM("Total Loan Amount") as total FROM "RAW DATA2"'
    res3 = execute_sql(query3)
    print(f"Result 3: {res3}")

if __name__ == "__main__":
    run_tests()
