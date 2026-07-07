# collect job posting from cib career website
# step 1: get job names and verify all data is there just by count
# try to get all pages and all jobs done
# TODO: get job descriptions

import requests
import json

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
        while param["pageNo"] <= pages:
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
                return Exception
            resp = resp.text
            job_desc[id] = resp
            print(counter)
        except Exception as E:
            print("Error occurred")
            print(E)
    return job_desc



url = "https://cibeg.taleo.net/careersection/rest/jobboard/searchjobs?lang=en&portal=8105020225"
job_info = get_job_id_title_location(url)
ids = [job[0] for job in job_info]
descriptions = get_job_descriptions(ids)

print(job_info[0])
