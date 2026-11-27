"""Remove secrets from text before it is printed, logged or written."""

from __future__ import annotations

import re

KEY_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9_\-]{8,}"),  # OpenAI and Anthropic style
    re.compile(r"AIza[0-9A-Za-z_\-]{20,}"),  # Google API keys
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{12,}"),
]


def redact(text: str, secrets: list[str] | tuple[str, ...] = ()) -> str:
    for secret in secrets:
        if secret and len(secret) >= 6:
            text = text.replace(secret, "[ключ скрыт]")
            # Providers sometimes echo a key's prefix and suffix around stars.
            text = re.sub(re.escape(secret[:4]) + r"[*.…]+" + re.escape(secret[-4:]), "[ключ скрыт]", text)
    for pattern in KEY_PATTERNS:
        text = pattern.sub(lambda m: (m.group(1) if m.groups() else "") + "[ключ скрыт]", text)
    return text
