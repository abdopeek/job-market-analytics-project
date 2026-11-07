import json

from database.connection import get_connection
import re
from extractor import call as extract_call


def clean_title(title):
    if "-" in title:
        idx = title.find(" - ")
        title = title[:idx]
    title = title.strip()
    return title


def clean_location(location):
    location = location[2:-2]
    location = location.split('-')
    if len(location) == 1:
        location = location[0]
    else:
        location = location[1]
    location = location.lower().title().strip()
    return location


def clean():
    conn = get_connection()
    cursor = conn.cursor()
    query = (
        "SELECT id, title, location, description "
        "FROM raw_jobs "
        "WHERE parse_status = 'complete' AND source = 'cib'"
    )
    cursor.execute(query)
    data = cursor.fetchall()
    for row in data:
        job_id = row[0]
        title = row[1]
        location = row[2]
        desc = row[3]

        # title cleaning
        title = clean_title(title)

        # location cleaning
        location = clean_location(location)

        update_query = (
            "UPDATE raw_jobs "
            "SET title = %s, location = %s,  "
            "parse_status = 'cleaned' "
            "WHERE id = %s"
        )
        # cursor.execute(
        #     update_query,
        #     (title, location, str(cleaned_sections), job_id),
        # )
        import json
        print(json.dumps(cleaned_sections, indent=2))
    conn.commit()
    cursor.close()
    conn.close()


def extract():
    

# print(json.dumps(clean_description(desc), indent=2))

clean()
