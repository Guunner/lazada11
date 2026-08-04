from lazada_api_cli.redaction import redact, redact_message, redact_text, redact_url


def test_recursive_redaction_is_case_insensitive_and_non_mutating() -> None:
    original = {
        "access_token": "access",
        "nested": {
            "APP_SECRET": "secret",
            "items": [{"refresh_token": "refresh"}, {"safe": "visible"}],
        },
        "Authorization": "Bearer token",
    }

    result = redact(original)

    assert result == {
        "access_token": "***",
        "nested": {
            "APP_SECRET": "***",
            "items": [{"refresh_token": "***"}, {"safe": "visible"}],
        },
        "Authorization": "***",
    }
    assert original["access_token"] == "access"
    assert original["nested"]["APP_SECRET"] == "secret"


def test_url_query_redaction_preserves_non_sensitive_parameters() -> None:
    value = "https://example.test/callback?code=one&state=visible&access_token=two&sign=three"

    result = redact_url(value)

    assert "state=visible" in result
    assert "code=%2A%2A%2A" in result
    assert "access_token=%2A%2A%2A" in result
    assert "sign=%2A%2A%2A" in result
    for secret in ("one", "two", "three"):
        assert secret not in result


def test_redact_handles_urls_nested_in_tuples() -> None:
    value = ("https://example.test/?refresh_token=hidden", {"code": "hidden"})

    assert redact(value) == (
        "https://example.test/?refresh_token=%2A%2A%2A",
        {"code": "***"},
    )


def test_redacted_text_is_length_limited() -> None:
    rendered = redact_text({"access_token": "hidden", "safe": "x" * 100}, limit=40)

    assert "hidden" not in rendered
    assert len(rendered) <= 40
    assert rendered.endswith("...")


def test_message_redaction_handles_assignments_bearer_tokens_and_known_values() -> None:
    value = "access_token=abc app_secret: xyz Authorization: Bearer bearer-value known-value safe"

    rendered = redact_message(value, known_secrets=("known-value",), limit=200)

    for secret in ("abc", "xyz", "bearer-value", "known-value"):
        assert secret not in rendered
    assert rendered.endswith(" safe")
