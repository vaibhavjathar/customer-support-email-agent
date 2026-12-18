"""Compare complete quantities instead of substrings of other policy values."""
import re
import unicodedata

_NUMBER = r"\d+(?:,\d{3})*(?:\.\d+)?"
_CLAIM = re.compile(
    rf"(?<![\w.,])(?:[$₹€£]\s*{_NUMBER}|(?:USD|EUR|INR|GBP)\s*{_NUMBER}|"
    rf"{_NUMBER}(?:\s*(?:-|–|—|to)\s*{_NUMBER})?\s*"
    r"(?:%|(?:business\s+|working\s+)?(?:minutes?|hours?|days?|weeks?|months?|years?)\b|"
    r"(?:USD|EUR|INR|GBP|percent)\b))",
    re.IGNORECASE,
)


def quantities(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    for match in _CLAIM.finditer(text):
        value = re.sub(r"(?<=\d)\s*(?:-|–|—|to)\s*(?=\d)", "-", match.group())
        value = re.sub(r"percent$", "%", value)
        value = re.sub(r"(minute|hour|day|week|month|year)s$", r"\1", value)
        yield re.sub(r"[,\s]", "", value)


def unsupported_quantity(answer, evidence):
    supported = set(quantities(evidence))
    return any(value not in supported for value in quantities(answer))
