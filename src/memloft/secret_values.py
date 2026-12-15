"""Telling whether a value in a settings file could be a secret. A wrong yes only keeps a setting on one machine, and a
wrong no sends a secret to the memory repo, so this leans towards yes."""

import re

# A key that says its value is secret, such as apiKey or auth_token. Not apiKeyHelper: that is a command.
_NAME = re.compile(
    r"(token|secret|pass(word|wd|phrase)|credential|authorization|cookie|(api|access|private|secret)[-_ ]?key)s?$",
    re.IGNORECASE,
)

_NOT_A_REFERENCE = r"(?![$%<{*])"  # $TOKEN, %TOKEN%, <token> and * stand for a value, and aren't one

_VALUES = [
    re.compile(pattern)
    for pattern in (
        # Formats that say what they are
        r"\b(sk|rk|pk)[-_](ant|live|test|proj|or)[-_][\w-]{8,}",
        r"\bsk-[A-Za-z0-9]{16,}",
        r"\b(gh[opsur]_|github_pat_|glpat-|hf_|npm_|pypi-|xox[a-z]-|xapp-|dop_v1_|SG\.)[\w.-]{8,}",
        r"\b(AKIA|ASIA)[A-Z0-9]{16}\b",
        r"\bAIza[\w-]{30,}",
        r"\beyJ[\w-]{8,}\.[\w-]{8,}",  # a JSON web token
        r"-----BEGIN [A-Z ]*PRIVATE KEY",
        r"\bAGE-SECRET-KEY-",
        # Places that hold one
        rf"(?i)\b(bearer|authorization:\s*basic)\s+{_NOT_A_REFERENCE}[\w.~+/=-]{{8,}}",
        rf"(?i)(token|secret|password|passwd|passphrase|(api|access|private)[-_]?key)[\"']?\s*[=:]\s*[\"']?"
        rf"{_NOT_A_REFERENCE}[^\s\"')]{{4,}}",
        rf"(?i)--?(token|secret|password|passwd|api-?key)[ =][\"']?{_NOT_A_REFERENCE}[^\s\"')]{{4,}}",
        rf"(?<![\w-])(-u ?|--user[ =])[\"']?[\w.@-]+:{_NOT_A_REFERENCE}[^\s\"')]+",
        rf"(?i)\bhttps?://{_NOT_A_REFERENCE}[^/\s@]+@",
        r"\b\w[\w+.-]*://[^/\s:@]*:(?![$%<{])[^/\s@]+@",
        # Long and random: letters and digits with nothing between them
        r"\b(?=[A-Za-z]*\d)(?=\d*[A-Za-z])[A-Za-z0-9]{32,}\b",
    )
]


def names_a_secret(key: str) -> bool:
    return _NAME.search(key) is not None


def holds_a_secret(value: object) -> bool:
    """Whether there could be a secret anywhere in a JSON value."""
    if isinstance(value, str):
        return any(pattern.search(value) for pattern in _VALUES)
    if isinstance(value, list):
        return any(holds_a_secret(item) for item in value)
    if isinstance(value, dict):
        return any(is_secret(key, inside) or holds_a_secret(key) for key, inside in value.items())
    return False


def is_secret(key: str, value: object) -> bool:
    """Whether the value of key could be a secret, or hold one."""
    return (names_a_secret(key) and bool(value) and not isinstance(value, bool | int | float)) or holds_a_secret(value)
