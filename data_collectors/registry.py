"""Every source the pipeline can collect from. Adding a Taleo employer is one entry here."""
from data_collectors.forasna import ForasnaCollector
from data_collectors.taleo import TaleoCollector
from data_collectors.wuzzuf import WuzzufCollector

# name -> function that builds the collector (built lazily so importing this module does no work)
SOURCES = {
    "cib": lambda: TaleoCollector(
        source="cib",
        company="Commercial International Bank",
        host="cibeg.taleo.net",
        career_section="cib_ex",
        portal="8105020225",
    ),
    "wuzzuf": lambda: WuzzufCollector(),
    "forasna": lambda: ForasnaCollector(),
}


def get_collector(name):
    try:
        return SOURCES[name]()
    except KeyError:
        raise ValueError(f"unknown source {name!r}; known sources: {', '.join(sorted(SOURCES))}") from None
