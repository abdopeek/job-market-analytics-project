from urllib.parse import unquote
from bs4 import BeautifulSoup
import requests

resp = requests.get("https://cibeg.taleo.net/careersection/cib_ex/jobdetail.ftl?job=260000Z3")

raw = resp.text

decoded = unquote(raw)

# Parse HTML
soup = BeautifulSoup(decoded, "html.parser")

text = soup.get_text(separator="\n", strip=True)

text = text.split("!|!!*!")
for t in text:
    print(t)