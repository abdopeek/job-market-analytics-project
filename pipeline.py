from data_collectors.registry import get_collector
from database.connection import get_connection
from database.db import upsert_raw_jobs

jobs = list(get_collector("cib").collect())
conn = get_connection()
counts = upsert_raw_jobs(conn, jobs)
conn.commit()
print(f"Collection complete: {dict(counts)}")
