"""Shared types for collectors, so every source hands the rest of the pipeline the same shape."""
from dataclasses import dataclass, asdict
from typing import Iterator, Optional, Protocol

# parse_status values a collector may set on a raw job
COMPLETE = "complete"   # description was found and cleaned
PARTIAL = "partial"     # page was fetched but no description could be cut out of it
FAILED = "failed"       # the page itself could not be fetched


@dataclass
class RawJob:
    source: str
    external_id: str
    title: Optional[str]
    company: Optional[str]
    location: Optional[str]
    url: str
    description_raw: Optional[str]      # the page exactly as fetched (None if the fetch failed)
    description: Optional[str]          # cleaned posting text (None if it could not be extracted)
    parse_status: str
    date_posted: Optional[str] = None
    extract_status: Optional[str] = None
    category: Optional[str] = None      # the source's own category tag(s), '; '-separated, if it has any
    source_fields: Optional[dict] = None  # the site's job-details box (experience, education, ...), source-specific keys

    def to_dict(self):
        return asdict(self)


class Collector(Protocol):
    """Anything with a `source` name and a collect() that yields RawJobs."""
    source: str

    def collect(self, limit: Optional[int] = None) -> Iterator[RawJob]:
        ...
