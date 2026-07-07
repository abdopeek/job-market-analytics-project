import psycopg2

conn = psycopg2.connect(
    host="localhost",
    database="job_market",
    user="postgres",
    password="REMOVED_PASSWORD"
)

cursor = conn.cursor()

job = {
    "source": "cib",
    "external_id": "12345",
    "title": "Data Engineer",
    "company": "Commercial International Bank",
    "location": "Cairo",
    "description": "Build data pipelines...",
    "url": "https://...",
    "posted_date": "2026-07-07"
}

query = ("INSERT INTO jobs (source, external_id, title, company, location, description, url, posted_date) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)")

cursor.execute(query, list(job.values()))
conn.commit()

