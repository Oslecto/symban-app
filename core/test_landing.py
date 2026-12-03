import json

import pytest

from core.landing import faq, script_json, structured_data


@pytest.mark.unit
class TestScriptJson:
    def test_cannot_close_the_script_element(self) -> None:
        encoded = script_json({"text": "</script><b>&"})

        assert "<" not in encoded and ">" not in encoded and "&" not in encoded
        assert json.loads(encoded) == {"text": "</script><b>&"}


@pytest.mark.unit
class TestStructuredData:
    def test_the_faq_is_the_one_on_the_page(self) -> None:
        entities = structured_data("https://symban.app")["@graph"][1]["mainEntity"]

        assert [(e["name"], e["acceptedAnswer"]["text"]) for e in entities] == faq()
