"""Content hashing: one stable fingerprint per posting text, used to spot edits and duplicates."""
import hashlib
import re
import unicodedata

_INVISIBLE = dict.fromkeys(map(ord, "​‌‍﻿"), None)


def normalize_text(text):
    """Lowercase, fold compatibility characters (nbsp, full-width, ...), drop invisible
    characters, collapse all whitespace. Two copies of a posting that differ only in
    spacing or case normalize to the same string."""
    if not text:
        return ""
    t = unicodedata.normalize("NFKC", text).translate(_INVISIBLE).lower()
    return re.sub(r"\s+", " ", t).strip()


def content_hash(description):
    """sha256 of the normalized description, or None when there is no text to hash."""
    normalized = normalize_text(description)
    if not normalized:
        return None
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()
