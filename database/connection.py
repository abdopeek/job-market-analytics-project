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
            password="123456789"
        )
        return _connection