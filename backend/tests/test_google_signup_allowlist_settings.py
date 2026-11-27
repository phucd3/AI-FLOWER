import pytest
from pydantic import ValidationError

from app.config import Settings


def test_exact_json_array_is_normalized(monkeypatch):
    monkeypatch.setenv("SOCIAL_GOOGLE_SIGNUP_ENABLED", "true")
    monkeypatch.setenv("SOCIAL_GOOGLE_SIGNUP_ALLOWLIST", ' ["Tester@GMAIL.COM"] ')
    assert Settings().social_google_signup_allowlist == {"tester@gmail.com"}


@pytest.mark.parametrize("value", ["tester@gmail.com", '"[\"tester@gmail.com\"]"', '["*@gmail.com"]', '{"all":true}'])
def test_non_array_or_wildcard_fails_closed_without_leaking_input(monkeypatch, value):
    monkeypatch.setenv("SOCIAL_GOOGLE_SIGNUP_ALLOWLIST", value)
    monkeypatch.setenv("SOCIAL_GOOGLE_SIGNUP_ENABLED", "false")
    assert Settings().social_google_signup_allowlist == frozenset()
    monkeypatch.setenv("SOCIAL_GOOGLE_SIGNUP_ENABLED", "true")
    with pytest.raises(ValidationError, match="must be a JSON array of exact email addresses") as error:
        Settings()
    assert value not in str(error.value)
