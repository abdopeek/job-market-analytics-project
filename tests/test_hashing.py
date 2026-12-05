import pytest

from database.hashing import content_hash, normalize_text


def test_normalize_collapses_whitespace_case_and_invisible_characters():
    assert normalize_text("  Hello  WORLD\n\n\tagain​ ") == "hello world again"


def test_same_text_different_formatting_hashes_equal():
    assert content_hash("Job Purpose:\nLead the team") == content_hash("job  purpose: lead   the team ")


def test_different_text_hashes_differ():
    assert content_hash("3 years of experience") != content_hash("5 years of experience")


def test_arabic_text_is_supported():
    assert content_hash("خبرة ٣ سنوات") == content_hash("خبرة  ٣  سنوات")


@pytest.mark.parametrize("empty", [None, "", "   \n\t "])
def test_no_text_means_no_hash(empty):
    assert content_hash(empty) is None


def test_hash_is_a_sha256_hex_digest():
    h = content_hash("abc")
    assert len(h) == 64 and int(h, 16) >= 0
