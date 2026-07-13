import psycopg2

_connection = None

def get_connection():
    global _connection
    if _connection is None:
        print("creating db connection")
        _connection = psycopg2.connect(
            host="localhost",
            database="job_market",
            user="postgres",
            password="REMOVED_PASSWORD"
        )
        return _connection