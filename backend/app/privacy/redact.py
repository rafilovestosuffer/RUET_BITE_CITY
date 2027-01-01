"""Phone numbers never enter our storage, our logs or an LLM prompt.

The city sends one-time codes itself, so the service never needs a phone number.
Everything that arrives from the city passes through `scrub` first.
"""
import re
from typing import Any

_D = r"[\dX০-৯]"
_PHONE = re.compile(
    rf"(?<![\w-])(?:\+?৮৮|\+?88)?[0০]?[1১][3-9X৩-৯]{_D}{{2}}[\s-]?{_D}{{3}}[\s-]?{_D}{{3}}(?!{_D})"
)
MASK = "[phone removed]"
_PHONE_KEYS = {"phone", "mobile", "msisdn"}


def mask_text(text: str) -> str:
    return _PHONE.sub(MASK, text)


def scrub(value: Any) -> Any:
    """Return a copy of a JSON value with phone fields dropped and phone numbers masked."""
    if isinstance(value, dict):
        return {k: (MASK if k in _PHONE_KEYS and v else scrub(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [scrub(v) for v in value]
    if isinstance(value, str):
        return mask_text(value)
    return value
