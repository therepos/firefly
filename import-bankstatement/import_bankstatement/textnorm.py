"""Turn bank descriptions into a stable merchant key."""
import re

_NOISE = re.compile(
    r"\b(pte|ltd|limited|sg|sgp|singapore|s'pore|pt|co|inc|llc|"
    r"nets|visa|mastercard|mcc|debit|purchase|pos|card|xx+\d*|ref\w*|"
    r"\d{2}[a-z]{3}\d{0,4}|\d+)\b", re.I)


def merchant_key(description: str) -> str:
    s = description.lower()
    s = re.sub(r"[^a-z0-9& ]+", " ", s)
    s = _NOISE.sub(" ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return " ".join(s.split()[:4])
