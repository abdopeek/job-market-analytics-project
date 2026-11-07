from database.connection import get_connection


def insert_jobs(jobs):
    conn = get_connection()
    cursor = conn.cursor()
    counter = 0
    query = (
        "INSERT INTO raw_jobs (source, external_id, title, company, location, description_raw, description, url, parse_status, extract_status, date_posted) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (source, external_id) DO NOTHING")
    for job in jobs:
        external_id = job["external_id"]
        source = job['source']
        location = job['location']
        url = job['url']
        title = job['title']
        company = job['company']
        description_raw = job['description_raw']
        description = job['description']
        date_posted = job['date_posted']
        parse_status = job['parse_status']
        extract_status = job['extract_status']
        cursor.execute(query, [source, external_id, title, company, location, description_raw, description, url, parse_status, extract_status, date_posted])
        counter += 1
        print(f"job {counter} inserted")

    conn.commit()
    print(f"{counter} job(s) inserted into database")


