import pytest

from app.core.rules import RuleConfigError, SpecialCheckRules


def test_rule_loader_preserves_explicit_false_boolean_values():
    rules = SpecialCheckRules.from_dict(
        {
            "elements": {
                "require_sources": False,
                "require_source_mention": False,
            }
        }
    )

    assert rules.elements.require_sources is False
    assert rules.elements.require_source_mention is False


def test_rule_loader_rejects_string_boolean_instead_of_treating_it_as_true():
    with pytest.raises(RuleConfigError, match="require_sources"):
        SpecialCheckRules.from_dict(
            {"elements": {"require_sources": "false"}}
        )


@pytest.mark.parametrize(
    ("section", "key", "value"),
    [
        ("elements", "title_max_chars", 0),
        ("elements", "content_min_chars", -1),
        ("format", "max_paragraph_chars", 0),
    ],
)
def test_rule_loader_rejects_invalid_length_limits(section, key, value):
    with pytest.raises(RuleConfigError, match=key):
        SpecialCheckRules.from_dict({section: {key: value}})
