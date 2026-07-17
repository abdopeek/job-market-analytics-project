"""
schema for "transformed" job:
    job id
    job title
    seniority
    company
    city
    experience min/max (if mentioned)
    education
    skills
    description (responsibilities and such) (maybe optional)

start with simplest cleaning -> clean title
    if theres a dash in the title, it seems its the location for all cib jobs, is that a collector issue?
    normalize names, all lowercase then capitalize
    remove whitespace


"""

from database.connection import get_connection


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


def clean_description(desc):
    SECTION_HEADERS = [
        "Job Purpose",
        "Job PURPOSE",
        "Description",
        "Job Description",
        "Key Accountabilities",
        "Day-to-day Operations",
        "policies, processes and procedures",
        "compliance",
        "qualifications & experience",
        "qualifications",
        "skills",
        
    ]


def clean():
    conn = get_connection()
    cursor = conn.cursor()
    query = "SELECT FROM raw_jobs WHERE parse_status = 'complete' AND source = 'cib'"  # only get rows with full data
    cursor.execute(query)
    data = cursor.fetchall()
    for row in data:
        desc = row[7]
        location = row[5]
        title = row[3]

        # title cleaning
        title = clean_title()

        # location cleaning
        location = clean_location(location)

        # description cleaning

