# collect job posting from cib career website
# step 1: get job names and verify all data is there just by count
# try to get all pages and all jobs done
# TODO: get job title and id
# TODO: get job descriptions
# TODO: get job location
# TODO: compile jobs

from bs4 import BeautifulSoup
import re
from urllib.parse import unquote
import requests

headers = {
    "Host": "cibeg.taleo.net",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:152.0) Gecko/20100101 Firefox/152.0",
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate, br, zstd",
    "Referer": "https://cibeg.taleo.net/careersection/cib_ex/jobsearch.ftl?lang=en",
    "Content-Type": "application/json",
    "tz": "GMT+03:00",
    "tzname": "Africa/Cairo",
    "X-Requested-With": "XMLHttpRequest",
    "Origin": "https://cibeg.taleo.net",
    "Cookie": "locale=en",
    "Sec-Fetch-Dest": "empty",
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Site": "same-origin",
    "Connection": "keep-alive",
}
param = {
    "multilineEnabled": True,
    "sortingSelection": {
        "sortBySelectionParam": "3",
        "ascendingSortingOrder": "false"
    },
    "fieldData": {
        "fields": {
            "KEYWORD": "",
            "LOCATION": ""
        },
        "valid": True
    },
    "filterSelectionParam": {
        "searchFilterSelections": [
            {
                "id": "POSTING_DATE",
                "selectedValues": []
            },
            {
                "id": "LOCATION",
                "selectedValues": []
            },
            {
                "id": "JOB_FIELD",
                "selectedValues": []
            },
            {
                "id": "ORGANIZATION",
                "selectedValues": []
            }
        ]
    },
    "advancedSearchFiltersSelectionParam": {
        "searchFilterSelections": [
            {
                "id": "ORGANIZATION",
                "selectedValues": []
            },
            {
                "id": "LOCATION",
                "selectedValues": []
            },
            {
                "id": "JOB_FIELD",
                "selectedValues": []
            },
            {
                "id": "JOB_NUMBER",
                "selectedValues": []
            },
            {
                "id": "URGENT_JOB",
                "selectedValues": []
            }
        ]
    },
    "pageNo": 1
}


def get_job_id_title_location(url):
    job_count = 0
    job_info = []
    try:
        resp = requests.post(url=url, json=param, headers=headers)
        stat = resp.status_code
        if stat != 200:
            return Exception
        resp = resp.json()
        pages = -(resp["pagingData"]["totalCount"] // -resp["pagingData"]["pageSize"])
        while param["pageNo"] <= pages:  # only first page for now, change later
            job_count += len(resp["requisitionList"])
            for job in resp["requisitionList"]:
                job_id = job["contestNo"]
                job_title = job["column"][0]
                job_location = job['column'][2]
                job_info.append([job_id, job_title, job_location])
            param["pageNo"] += 1
            resp = requests.post(url=url, json=param, headers=headers)
            resp = resp.json()

        return job_info

    except Exception as E:
        print("Error occured")
        print(E)


def get_job_descriptions(ids):
    url = "https://cibeg.taleo.net/careersection/cib_ex/jobdetail.ftl?job="
    job_desc = {}
    counter = 0

    for id in ids:
        counter += 1
        try:
            resp = requests.get(url+id)
            if resp.status_code != 200:
                resp = None
            resp = resp.text
            job_desc[id] = resp
            print(counter)
        except Exception as E:
            resp = None
            job_desc[id] = resp
            print(counter)
            print("Error occurred")
            print(E)
    return job_desc, counter


def compile_jobs(descriptions, job_info):
    failed = 0
    compiled_jobs = []
    for job in job_info:
        job_id = job[0]
        job_title = job[1]
        job_location = job[2]
        raw_description = descriptions[job_id]
        job_description = clean_description(raw_description)
        url = "https://cibeg.taleo.net/careersection/cib_ex/jobdetail.ftl?job="
        if job_description is None:
            failed += 1
            parse_status = "partial"
        if raw_description is None:
            failed += 1
            parse_status = "failed"
        parse_status = "complete"
        compiled_jobs.append({
            "source": "cib",
            "external_id": job_id,
            "title": job_title,
            "company": "Commercial International Bank",
            "description_raw": raw_description,
            "description": job_description,
            "location": job_location,
            "url": url+job_id,
            "parse_status": parse_status,
            "posted_date": None
        })
    return compiled_jobs, failed


def clean_description(description):
    if description is None:
        return description
    soup = BeautifulSoup(description, "html.parser")
    history = soup.find("input", {"id": "initialHistory"})
    encoded = history['value']
    html_desc = unquote(encoded)
    desc = BeautifulSoup(html_desc, 'html.parser').get_text(separator="\n", strip=True)
    pattern = r"(?i)Job\s+PURPOSE\\?:?\s*([\s\S]*?)(?=Job\s+PURPOSE\\?:?|\Z)"
    pattern2 = r"(?i)key\s+accountabilities\\?:?\s*([\s\S]*?)(?=key\s+accountabilities\\?:?|\Z)"
    matches = list(re.finditer(pattern, desc))
    if not matches:
        matches = list(re.finditer(pattern2, desc))
    if not matches:  # no matches whatsoever, cannot clean the description
        return None

    wanted = matches[1].group(0)
    if "<" in wanted:
        idx = wanted.find("<")
        wanted = wanted[:idx]

    if wanted.count("Qualifications") > 1:
        first_idx = wanted.find("Qualifications")
        second_idx = wanted.find("Qualifications", first_idx + 1)
        wanted = wanted[:second_idx]

    wanted = wanted.replace("!|!!*!", "\n\n")
    wanted = wanted.replace("!|!", "\n")

    wanted = wanted.replace("\\:", ":")

    wanted = re.sub(r"\n{3,}", "\n\n", wanted)
    wanted = re.sub(r"[ \t]+\n", "\n", wanted)

    wanted = wanted.strip()

    return wanted


def main():
    url = "https://cibeg.taleo.net/careersection/rest/jobboard/searchjobs?lang=en&portal=8105020225"
    job_info = get_job_id_title_location(url)
    ids = [job[0] for job in job_info]
    descriptions, counter = get_job_descriptions(ids)

    compiled_jobs, failed = compile_jobs(descriptions, job_info)

    print(f"""
        Jobs compiled: {counter},
        Jobs with no description: {failed}
        Completion rate: {(counter-failed) / counter}
    """)
    return compiled_jobs

# main()
