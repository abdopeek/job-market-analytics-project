from database.connection import get_connection
import re


def should_merge(prev, curr):
    prev = prev.strip()
    curr = curr.strip()

    if not prev or not curr:
        return False

    # Merge if previous line obviously continues
    if prev.endswith((
        ",", ":", ";", "/", "-", "(", "of", "and", "or", "to",
        "with", "for", "in", "on", "by", "including", "the"
    )):
        return True

    # Merge if current line starts lowercase
    # Example:
    # internal or external IT audit
    # or a related discipline...
    if curr[0].islower():
        return True

    # Merge if current line is just a bullet/symbol
    if curr in {"§", "•", "-", "·"}:
        return True

    # Merge if current line is only punctuation
    if re.fullmatch(r"[§•·\-]+", curr):
        return True

    # Merge if previous line ends with a number then period
    # e.g. "1." followed by text
    if re.fullmatch(r"\d+\.", prev):
        return True
    if prev.endswith(("st", "nd", "rd", "th")):
        return True
    if re.fullmatch(r"[a-zA-Z]\.", prev):
        return True
    if prev.endswith("·"):
        return True

    return False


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


def clean_description(desc, merge_dot_bullets=True):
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

    REMOVE_CHARS = {
        ord("\u200b"): None,
        ord("\u200c"): None,
        ord("\u200d"): None,
        ord("\ufeff"): None,
        ord("\xa0"): " ",
    }

    desc = desc.translate(REMOVE_CHARS)

    desc = re.sub(r"[ \t]+", " ", desc)
    desc = re.sub(r"\n{2,}", "\n", desc)
    desc = desc.strip()

    sections = {}
    merged = []
    lines = desc.splitlines()

    bullet_list = False

    for line in lines:
        line = line.strip()
        line = re.sub(r"(\d+)\.(\S)", r"\1. \2", line)
        line = re.sub(r"(\d+)\s+(st|nd|rd|th)\b", r"\1\2", line)
        line = line.strip("§• ").strip()
        header = line.lower().rstrip(":")
        if not line:
            continue
        if header in SECTION_HEADERS:
            merged.append(line.lower().rstrip(":"))
            bullet_list = False  # a new section always resets bullet state
            continue
        if re.fullmatch(r"[a-zA-Z]\.", line):
            merged.append(line)
            continue
        if line == "·":
            bullet_list = True
            continue
        if bullet_list:
            merged.append(line)
            bullet_list = False
            continue
        if merged and should_merge(merged[-1], line):
            merged[-1] += " " + line
        else:
            merged.append(line)

    current_section = ""
    for line in merged:
        header = line.lower()

        header = re.sub(r"[§•·]", "", header)  # remove bullets
        header = re.sub(r"\s+", " ", header)  # normalize whitespace
        header = header.rstrip(":").strip()
        if header in SECTION_HEADERS:
            current_section = header

            if current_section not in sections:
                sections[current_section] = []
            continue
        if current_section:
            if line not in sections[current_section]:
                sections[current_section].append(line)
            else:
                continue
    return sections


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

        # description cleaning
        cleaned_sections = clean_description(desc)

        update_query = (
            "UPDATE raw_jobs "
            "SET title = %s, location = %s, description = %s, "
            "parse_status = 'cleaned' "
            "WHERE id = %s"
        )
        cursor.execute(
            update_query,
            (title, location, str(cleaned_sections), job_id),
        )

    conn.commit()
    cursor.close()
    conn.close()


desc = """
Job PURPOSE:
To perform the operational functions related to cash area including cash/non-cash transactions and provides a superior service level to all customers.
KEY ACCOUNTABILITIES
Operational Functions
• Perform all the ATM functions including preparing daily proof sheet , handling captured cards , filling along with the replenishment of  onsite ATM machines and reports any malfunctions for repairs and maintenance.
• Introduce alternative channels to customers to reduce traffic in branches according to bank SOP’s.
• Process all the cash counter transactions accurately in accordance with the set objectives.
• Manage the branch daily cash needs with Head Teller for better coordination of cash shipments between the branch and central vault.
• Investigate thoroughly any differences in balancing and reconciliation of cash and other security items by following the standard process of checking / scrutiny / investigation as outlined in Branch standard operating procedure manual.
• Cross sell products based on customer potential and needs without affecting their primary work and service standards contributing in the achievement of the branches KPIs.
• Adhere to the bank standards related to the average waiting & serving time in addition to the productivity reports.
• Maintain zero cash shortages and excesses at counter to ensure maximum control on cash balance.
• Maintain accurate checking on all end of day reports and rectifying of highlighted discrepancies to ensure all controls and procedures are adhered to.
• Check counterfeit currencies, checks and identities.
Reporting
• Handle customer requests efficiently and raise any problems to the Head Teller/Operation Supervisor in order to meet customer satisfaction & to reach customer delight
• Be attentive to any possible frauds and risks and provide customer feedback to direct supervision.
• Deviations and exceptions reporting in branch monthly exception report in a timely manner
Policies, Processes and Procedures
• Follows all relevant department policies, processes, standard operating procedures and instructions so that work is carried out in a controlled and consistent manner.
• Maintain regular consistent and professional attendance, punctuality, personal appearance, and adherence to relevant health & safety procedures
• Adhere to the bank clean desk policy
Day- to-day operations
• Follows the day-to-day operations related to own jobs in the  concerned department to ensure continuity of work
Compliance:
• Complies with all relevant CBE regulations, banking laws, AML regulations and internal CIB policies and code of conduct in order to maintain CIB’s sound legal position and mitigate any potential risks."
Qualifications:
• Bachelor’s degree of commerce, business administration, accounting or   its equivalent
•  (0-2) Years of experience
Skills
• Good command of English and Arabic languages
• Communication Skills
• Problem Solving Skills
• Service Oriented
• Process Oriented
• Adept in using basic software such as office, internet and e-mail
"""
import json
print(json.dumps(clean_description(desc), indent=2))