import pytest

from memloft.secret_values import holds_a_secret, is_secret

RANDOM = "a1B2c3D4" * 5  # put together here, so that no secret scan takes these tests for a leak


@pytest.mark.parametrize(
    "text",
    [
        "sk-ant-" + RANDOM,
        "ghp_" + RANDOM,
        "github_" + "pat_" + RANDOM,
        "AKIA" + "ABCDEFGH12345678",
        "eyJ" + RANDOM + "." + RANDOM,
        "-----BEGIN OPENSSH " + "PRIVATE KEY-----",
        f"Bash(curl -H 'Authorization: Bearer {RANDOM}' https://example.com)",
        "Bash(API_TOKEN=hunter22 ./deploy.sh:*)",
        "Bash(mysql --password hunter22)",
        "Bash(curl " + "-u" + " you:hunter22 https://example.com)",
        "https://you:hunter22@example.com/repo.git",
        "https://" + RANDOM + "@example.com/repo.git",
        "postgres://app:hunter22@db/app",
        f"Bash(login {RANDOM})",
    ],
)
def test_text_that_could_hold_a_secret(text: str) -> None:
    assert holds_a_secret(text)
    assert holds_a_secret([{"deep": ["fine", text]}])


@pytest.mark.parametrize(
    "text",
    [
        "Bash(git log:*)",
        "Bash(npm token:*)",
        "Read(./secrets/**)",
        "WebFetch(domain:docs.example.com)",
        "mcp__claude_ai_Google_Calendar__list_events",
        "Bash(curl -H 'Authorization: Bearer $TOKEN' https://example.com)",
        "Bash(API_TOKEN=$(cat token) ./deploy.sh)",
        "Bash(curl --user-agent:test)",
        "git@github.com:you/app.git",
        "ssh://git@github.com/you/app.git",
        "Basic formatting only",
        "/home/you/.local/bin/check-tokens.sh",
        "claude-opus-5-5",
    ],
)
def test_ordinary_text(text: str) -> None:
    assert not holds_a_secret(text)


def test_a_key_can_say_its_value_is_secret() -> None:
    for key in ("apiKey", "api_key", "authToken", "PASSWORD", "Authorization", "credentials"):
        assert is_secret(key, "hunter2")
    assert is_secret("credentials", {"user": "you"})
    assert holds_a_secret({"headers": {"Authorization": "hunter2"}})
    for key, value in (("apiKeyHelper", "~/bin/key.sh"), ("maxTokens", 5), ("token", ""), ("showToken", True)):
        assert not is_secret(key, value)
