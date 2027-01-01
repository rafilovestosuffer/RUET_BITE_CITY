"""Phone numbers never enter our storage, our logs or an LLM prompt.

The city sends one-time codes itself, so the service never needs a phone number.
Everything that arrives from the city passes through `scrub` first.
"""
import hashlib
import re
from typing import Any

_D = r"[\dX০-৯]"
_SEP = r"[\s.()/_-]{0,2}"
_PHONE = re.compile(      # not inside a longer number, and not the digits of an id such as TX-0171234567
    rf"(?<![\d০-৯])(?<![A-Z]-)(?:(?:\+|00)?(?:88|৮৮){_SEP})?[0০]?{_SEP}[1১][3-9X৩-৯](?:{_SEP}{_D}){{8}}(?!{_D})"
)
MASK = "[phone removed]"
_PHONE_KEYS = {"phone", "mobile", "msisdn"}
_CODE_KEYS = {"code"}


def code_token(code: str) -> str:
    """A one-time code is compared, never kept: only this one-way token is stored."""
    digits = "".join(ch for ch in str(code).translate(str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")) if ch in "0123456789")
    return "otp:" + hashlib.sha256(("golden-hour|" + digits).encode()).hexdigest()[:20] if digits else ""


def hide_codes(text: str) -> str:
    """Replace every 4-8 digit number in a one-time-code answer with its one-way token, before it is stored or read."""
    plain = text.translate(str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789"))
    return re.sub(r"(?<![\w-])\d{4,8}(?!\d)", lambda m: code_token(m.group(0)), plain)


def mask_text(text: str) -> str:
    return _PHONE.sub(MASK, text)


def scrub(value: Any) -> Any:
    """Return a copy of a JSON value with phone fields dropped and phone numbers masked."""
    if isinstance(value, dict):
        return {k: (MASK if k in _PHONE_KEYS and v else code_token(v) if k in _CODE_KEYS and isinstance(v, str) and not v.startswith("otp:") else scrub(v))
                for k, v in value.items()}
    if isinstance(value, list):
        return [scrub(v) for v in value]
    if isinstance(value, str):
        return mask_text(value)
    return value
