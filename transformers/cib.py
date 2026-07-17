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
        "job purpose",
        "description",
        "job description",
        "key accountabilities",
        "day-to-day operations",
        "policies, processes and procedures",
        "policies, processes, and procedures",
        "compliance",
        "qualifications & experience",
        "qualifications",
        "skills",
        "qualification & experience"
    ]

    sections = {}

    # find where the header is in the text, and then take all the text till the next header
    current_section = ""
    lines = desc.splitlines()
    for line in lines:
        if not line:
            continue
        if line.strip().lower().rstrip(":") in SECTION_HEADERS:
            current_section = line.strip().lower().rstrip(":")
            if current_section not in sections.keys():
                sections[current_section] = []
            continue
        if current_section:
            sections[current_section].append(line)

    return sections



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


desc = """
Job Purpose:
To execute the Technology Risk Management activities by evaluating risks and providing on demand advisory to improve technology risk remediation.
1.
Perform directly to rollout independent Technology Risk Assessments in the following scenarios:
a.
Technology Projects and Digital Transformation. ​
b.
Reviews of First Line Function effectiveness for Technology Risk controls​
c.
On demand following technology incidents.
2.
Assist risk owners on design & implementation of Technology Risk Remediation Plans by providing expertise (Technical, functional and procedural) and provide guidance for risk based decisions.
3.
Identify and validate Technology Risks upon reviewing Internal & External Audit Reports, Technology Risk Notes, Technology Incidents and contribute to their associated action plans to mitigate the same.
4.
Handle all of the Technology Risk Management Activities including but not limited to reviewing & qualifying the different risk notes and ensuring the relevant updates are reflected in the central risk register, communicating and notifying risk owners with relevant technology risks, coordinating with the relevant stakeholders on the different risk remediation plans.
5.
Update the different Technology Risk Management Documentation Corpus
6.
Assessment of metrics and Key Risk Indicators breaches to monitor the effectiveness of the controls and ensure proper risk mitigation.
7.
Contribute with relevant departments to identify risks, risk gaps and early warning signals for Technology Risks that could arise from any change in systems, services, processes or procedures.
Policies, Processes, and Procedures
Follow all relevant department policies, processes, and standards operating procedures and instructions so that work is carried out in an controlled and consistent manner
8.
Assist in defining, maintaining and enriching Technology Risk Managements’ Metrics, Taxonomy and Severity Scale as well as proficiently practice Technology Risk Management techniques, methods and tools that were designed to ensure that all Technology risks are adequately captured and managed. Moreover, prepare training materials and carry out communications activities in alignment with relevant stakeholders in order to improve mindset and knowledge.
9.
Track and follow up with 1
st
Line of Defense of the Technology risks, which are still under assessment in the centralized risk register.
10.   Assist in reviewing the different risk treatment plans related to Technology Risk Management in cooperation with relevant stakeholders prior submitting to the relevant committees, to ensure effective response to identified technology risks
Policies, Processes, and Procedures
11.Follow all relevant department policies, processes, and standards operating procedures and instructions so that work is carried out in an controlled and consistent manner
Day-to-Day Operations
12.Follow the day-to-day operations related to own jobs in the
Security & Technology Risk Management
department to ensure continuity of work
Compliance
13.Comply with all relevant CBE regulations, banking laws, AML regulations and internal CIB policies and code of conduct in order to maintain CIB’s sound legal position and mitigate any potential risks

Qualification & Experience
§
Bachelor of Engineering, Computer Science, Information Technology or its equivalent.
§
For Officer 3 – 5 years in Information Technology,
internal or external IT audit
or a related discipline with Risk Management background.
§
For Senior Officer 5 – 8 in Information Technology,
internal or external IT audit
or a related discipline with Risk Management background.
§
Good knowledge of the Banking business environment, technology controls and Risk Management.
§
Knowledge & experience with at least one of the Risk Management Framework: ISO31K, FAIR.
§
Recommended relevant industry certifications, including but not limited to:
·
Risk Manager ISO 27005
·
IT Infrastructure Library (ITIL) Foundation.
·
GIAC Critical Controls Certification (GCCC).
·
Certified Information System Auditor (CISA)
·
Certified Risk and information Systems Control (CRISC)

Qualification & Experience
§
Bachelor of Engineering, Computer Science, Information Technology or its equivalent.
§
For Officer 3 – 5 years in Information Technology,
internal or external IT audit
or a related discipline with Risk Management background.
§
For Senior Officer 5 – 8 in Information Technology,
internal or external IT audit
or a related discipline with Risk Management background.
§
Good knowledge of the Banking business environment, technology controls and Risk Management.
§
Knowledge & experience with at least one of the Risk Management Framework: ISO31K, FAIR.
§
Recommended relevant industry certifications, including but not limited to:
·
Risk Manager ISO 27005
·
IT Infrastructure Library (ITIL) Foundation.
·
GIAC Critical Controls Certification (GCCC).
·
Certified Information System Auditor (CISA)
·
Certified Risk and information Systems Control (CRISC)
"""
print(clean_description(desc))
