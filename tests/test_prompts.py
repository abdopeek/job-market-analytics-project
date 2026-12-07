import pytest

from transformers import prompts
from transformers.prompts import NoPromptError, SourcePrompt, get_prompt, registered_sources

# the JSON keys the validator (extractor.assign / convert) reads; every prompt must ask for them
CONTRACT_KEYS = ["purpose", "responsibilities", "subsection", "lines", "qualifications", "skills",
                 "headings", "ignore", "wrapped"]


@pytest.mark.parametrize("source", registered_sources())
def test_every_registered_prompt_honours_the_output_contract(source):
    prompt = get_prompt(source)
    system = prompt.system()
    assert prompt.source == source and prompt.version
    assert "__EXTRA_OMIT__" not in system
    for key in CONTRACT_KEYS:
        assert f'"{key}"' in system, f"{source} prompt never mentions {key!r}"


def test_omit_list_is_added_to_the_ignore_rule():
    p = SourcePrompt("x", "v1", "ignore: junk__EXTRA_OMIT__.", omit=("Benefits", "About us"))
    assert p.system() == ("ignore: junk. Also ignore any section titled 'Benefits', 'About us' "
                          "(its heading line and every line under it).")


def test_no_omit_list_leaves_the_template_alone():
    assert SourcePrompt("x", "v1", "ignore: junk__EXTRA_OMIT__.").system() == "ignore: junk."


def test_unknown_source_names_the_registered_ones():
    with pytest.raises(NoPromptError, match="cib"):
        get_prompt("nope")
    assert "cib" in registered_sources()


def test_cib_prompt_is_unchanged_since_the_real_extractions_were_made():
    # the 172 stored CIB extractions were made with this exact text at version v1; if you edit the template,
    # bump the version too (otherwise old rows would be reused as if they were made with the new prompt)
    import hashlib
    prompt = get_prompt("cib")
    if prompt.version == "v1":
        digest = hashlib.sha256(prompt.system().encode("utf-8")).hexdigest()
        assert digest == PINNED_CIB_V1_SHA256, "CIB prompt text changed but its version is still v1: bump the version"


PINNED_CIB_V1_SHA256 = "f2e778f0df612e8eddb705d546dd7eb86094f8494b78ce65cd964e769dfa587a"


def test_wuzzuf_v2_handles_paragraph_duties():
    # v2 added the "duties inside a paragraph" rule; the version must change whenever that text does
    p = get_prompt("wuzzuf")
    assert p.version == "v2"
    assert "inside a paragraph" in p.system()


def test_forasna_prompt_is_registered_and_arabic_aware():
    p = get_prompt("forasna")
    assert p.version == "v1" and "المتطلبات" in p.system() and "المزايا" in p.omit
