"""Shared helpers for the credential tests: random keys, a long random secret and a leak check."""

import base64
import os
import secrets
from collections.abc import Iterable

from app.security.secret_box import SecretBox

LEAK_WINDOW = 6


def new_key() -> bytes:
    return os.urandom(32)


def keys_spec(**keys: bytes) -> str:
    return ",".join(f"{key_id}:{base64.b64encode(key).decode()}" for key_id, key in keys.items())


def new_secret_value() -> str:
    return "ghp_" + secrets.token_urlsafe(30)


def box_with(current: str, **keys: bytes) -> SecretBox:
    return SecretBox(keys, current)


def leaked_fragments(secret: str, haystacks: Iterable[str | bytes]) -> list[str]:
    """Every substring of `secret` of LEAK_WINDOW+ characters that appears in any haystack (text or bytes)."""
    texts: list[str] = []
    for haystack in haystacks:
        if isinstance(haystack, bytes):
            texts.extend([haystack.decode("latin-1"), haystack.hex()])
        else:
            texts.append(haystack)
    fragments = {secret[start : start + LEAK_WINDOW] for start in range(len(secret) - LEAK_WINDOW + 1)}
    # Any longer leaked substring contains a LEAK_WINDOW-long one, so checking those is enough.
    return sorted(fragment for fragment in fragments if any(fragment in text for text in texts))
