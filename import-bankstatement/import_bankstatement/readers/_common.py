"""Shared helpers for the statement readers (not a reader itself: the name starts with _)."""
import itertools
import re
from decimal import Decimal

from . import ReaderError

MONTHS = {m: i for i, m in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], 1)}
MON = r"(?:JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)"
AMT = r"\d{1,3}(?:,\d{3})*\.\d{2}"


def money(s):
    return Decimal(s.replace(",", ""))


def lines(text):
    """Each line with runs of spaces collapsed, so layout and plain text read the same."""
    for raw in text.replace("\f", "\n").splitlines():
        s = " ".join(raw.split())
        if s:
            yield s


def flat(text):
    """The whole text with each line's spacing collapsed: for searching and counting phrases.

    `pdftotext -layout` pads the same words with a different number of spaces on different pages,
    so text is never compared or searched before it is flattened.
    """
    return "\n".join(lines(text))


def iso(day, mon, year):
    return f"{int(year):04d}-{MONTHS[mon.upper()]:02d}-{int(day):02d}"


def year_for(mon, stmt_month, stmt_year):
    """The year of a line dated `mon` on a statement for stmt_month/stmt_year.

    Lines can fall in the months either side of the statement month (card statements run
    mid-month to mid-month; interest can be posted on the 1st of the next month), so a December
    line on a January statement is from the year before, and a January line on a December
    statement is from the year after.
    """
    diff = MONTHS[mon.upper()] - int(stmt_month)
    if diff > 6:
        return stmt_year - 1
    if diff < -6:
        return stmt_year + 1
    return stmt_year


_LONG_DIGITS = re.compile(r"\d{8,}")
_LOOSE_NUMBER = re.compile(r"\s*\b(?:ref\s+)?\d{5,}\b(?!\.)", re.I)
_NRIC = re.compile(r"^[STFGM]\d{7}[A-Z]$", re.I)


def is_reference(s):
    """A detail line that is only a bank reference, an account number or filler."""
    s = s.strip()
    if re.match(r"^(?:OTHR|OTHER|REF\b.*|REF NO\b.*|PART/REF\b.*)$", s, re.I):
        return True
    if " " in s:
        return False
    digits = sum(c.isdigit() for c in s)
    return s.isdigit() or bool(_NRIC.match(s)) or (len(s) >= 10 and digits >= 5)


def mask(s):
    """Card and account numbers keep their last 4 digits; loose reference numbers go."""
    s = _LONG_DIGITS.sub(lambda m: "…" + m.group(0)[-4:], s)
    return _LOOSE_NUMBER.sub("", s).strip()


def describe(head, details):
    parts = [head.strip()] + [mask(d) for d in details if d.strip() and not is_reference(d)]
    parts = [re.sub(r"^[\s,:;]+|[\s,:;]+$", "", p) for p in parts]
    return " · ".join(p for p in parts if p)


def solve_directions(amounts, delta, hints):
    """Which lines are money in and which are out, given the change in balance across them.

    amounts: positive Decimals; delta: closing - opening balance for the group;
    hints: per line "in", "out" or None. Returns a list of "in"/"out", or raises ReaderError
    when the balance doesn't settle it (and the hints don't either).
    """
    n = len(amounts)
    if n == 0:
        if delta != 0:
            raise ReaderError("a balance changed with no lines to explain it")
        return []
    if n > 18:
        raise ReaderError("too many lines between two printed balances to check")
    fits = []
    for signs in itertools.product((1, -1), repeat=n):
        if sum(a * s for a, s in zip(amounts, signs)) == delta:
            fits.append(signs)
    if not fits:
        raise ReaderError("the lines don't add up to the balance printed after them")
    agree = [f for f in fits if all(h is None or (h == "in") == (s == 1) for h, s in zip(hints, f))]
    if len(agree) == 1:
        chosen = agree[0]
    elif len(fits) == 1:
        chosen = fits[0]   # the balance settles it even where a hint guessed wrong
    else:
        raise ReaderError("can't tell which lines are money in and which are out")
    return ["in" if s == 1 else "out" for s in chosen]
