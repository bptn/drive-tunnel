"""The company's Google connection and Ergo key, locked inside the installer. An unlock code opens them.

Everything is encrypted with one random key, and that key is stored once for each code, locked with the code.
A code has 100 random bits, so guessing one is not possible, even with the installer in hand. Python has no AES of
its own, so this uses HMAC-SHA256 as the cipher (a counter turned into a key stream) and as the seal over the result.
`installer/master.py` makes the codes and the locked file.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import time
from pathlib import Path

LETTERS = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # no I, L, O or U, which are easy to misread
FILE = Path(__file__).with_name("sealed.json")  # only in an installer made with `--sealed`
ROUNDS = 200_000


class WrongCode(Exception):
    pass


def new_code() -> str:
    text = "".join(secrets.choice(LETTERS) for _ in range(20))
    return "-".join(text[at:at + 5] for at in range(0, 20, 5))


def plain_code(text: str) -> str:
    """The code as it was made, however it was typed. Nothing if it cannot be one."""
    text = re.sub(r"[\s-]+", "", text).upper().replace("O", "0").replace("I", "1").replace("L", "1")
    return "-".join(text[at:at + 5] for at in range(0, 20, 5)) if re.fullmatch(f"[{LETTERS}]{{20}}", text) else ""


def _stream(key: bytes, nonce: bytes, data: bytes) -> bytes:
    inner = hmac.new(key, b"cipher", hashlib.sha256).digest()
    pad = b"".join(hmac.new(inner, nonce + at.to_bytes(8, "big"), hashlib.sha256).digest() for at in range(len(data) // 32 + 1))
    return bytes(a ^ b for a, b in zip(data, pad))


def _tag(key: bytes, text: bytes) -> bytes:
    return hmac.new(hmac.new(key, b"seal", hashlib.sha256).digest(), text, hashlib.sha256).digest()


def lock(key: bytes, data: bytes) -> str:
    nonce = secrets.token_bytes(16)
    text = nonce + _stream(key, nonce, data)
    return (text + _tag(key, text)).hex()


def unlock(key: bytes, locked: str) -> bytes | None:
    """What was locked, or None if this is not its key or anything in it was changed."""
    raw = bytes.fromhex(locked)
    text, tag = raw[:-32], raw[-32:]
    if len(raw) < 48 or not hmac.compare_digest(tag, _tag(key, text)):
        return None
    return _stream(key, text[:16], text[16:])


def _code_key(code: str, salt: str) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", code.encode(), bytes.fromhex(salt), ROUNDS)


def seal(details: dict, codes: list) -> str:
    key, salt = secrets.token_bytes(32), secrets.token_hex(16)
    return json.dumps({"version": 1, "made": time.time_ns(), "salt": salt, "keys": [lock(_code_key(code, salt), key) for code in codes],
                       "details": lock(key, json.dumps(details).encode())}, indent=1)


def open_with(text: str, code: str) -> dict:
    """The details inside. WrongCode if this code does not open it."""
    code = plain_code(code)
    try:
        bundle = json.loads(text)
        if not code or bundle["version"] != 1:
            raise WrongCode
        mine = _code_key(code, bundle["salt"])
        for locked in bundle["keys"]:
            key = unlock(mine, locked)
            details = unlock(key, bundle["details"]) if key else None
            if details is not None:
                return json.loads(details)
    except (ValueError, KeyError, TypeError):
        pass
    raise WrongCode


def bundle() -> str:
    """The locked file that came with this app, or nothing."""
    try:
        return FILE.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return ""


def made(text: str) -> int:
    """When a locked file was made, so an update can tell a newer one from an older one."""
    try:
        return int(json.loads(text)["made"])
    except (ValueError, KeyError, TypeError):
        return 0
