import hashlib

import pytest

from transformers.prompts import NoPromptError, get_prompt, registered_sources

# the JSON keys the validator (extractor.validate) reads; every prompt must ask for them
CONTRACT_KEYS = ["min_yoe", "max_yoe", "education_level", "certifications", "skills"]


@pytest.mark.parametrize("source", registered_sources())
def test_every_registered_prompt_honours_the_output_contract_and_rules(source):
    prompt = get_prompt(source)
    system = prompt.system()
    assert prompt.source == source and prompt.version
    for key in CONTRACT_KEYS:
        assert f'"{key}"' in system, f"{source} prompt never mentions {key!r}"
    for phrase in ("preferred", "not specified", "fresh", "lowest", "up to 3"):
        assert phrase in system.lower(), f"{source} prompt lacks the rule about {phrase!r}"


def test_unknown_source_names_the_registered_ones():
    with pytest.raises(NoPromptError, match="cib"):
        get_prompt("nope")
    assert "cib" in registered_sources()


# if the CIB text changes, bump its version (otherwise old rows would be reused as if made with the new prompt)
PINNED_CIB_V2_SHA256 = "e4575af63427508e3fbb6ead12b9de2ba4679e449e969c9413c7f2f7c9e50249"


def test_cib_prompt_text_is_pinned_to_its_version():
    prompt = get_prompt("cib")
    if prompt.version == "v2":
        digest = hashlib.sha256(prompt.system().encode("utf-8")).hexdigest()
        assert digest == PINNED_CIB_V2_SHA256, "CIB prompt text changed but its version is still v2: bump the version"


def test_versions_were_bumped_for_the_redesign():
    assert [get_prompt(s).version for s in ("cib", "wuzzuf", "forasna")] == ["v2", "v3", "v2"]
