"""POSB everyday Card: the monthly DBS Cards PDF statement.

Lines are DATE | DESCRIPTION | AMOUNT, with "CR" after payments and refunds. The printed
previous balance plus the lines must equal the card's SUB-TOTAL.
"""
import re

from . import ReaderError, Statement, Txn
from ._common import AMT, MON, describe, flat, iso, lines, money, year_for

NAME = "POSB Credit Card"
ACCOUNT = "posb_credit_card"
CARD = "POSB everyday"

_TXN = re.compile(rf"^(\d{{2}}) ({MON}) (.+?) ({AMT})( CR)?$", re.I)
_PRINTED = re.compile(rf"STATEMENT PRINTED ON (\d{{1,2}}) ({MON}) (\d{{4}})\b", re.I)
_STMT_DATE = re.compile(rf"^(\d{{1,2}}) ({MON}) (\d{{4}}) \$?{AMT}\b", re.I)
_FOREIGN = re.compile(r"^([A-Z][A-Z .]+?) (\d+(?:,\d{3})*\.\d{2})$")
_SECTION = re.compile(r"^(.+?) CARD NO\.?:", re.I)
_SKIP = re.compile(r"^(?:Credit Cards|Statement of Account|\d+ of \d+|PDS_\S+|NEW TRANSACTIONS\b.*|"
                   r"DATE DESCRIPTION AMOUNT.*|REF NO\b.*)$", re.I)


def detect(path, text):
    text = flat(text)
    return "Credit Cards" in text and f"{CARD} CARD NO" in text and "PREVIOUS BALANCE" in text


def parse(path, text):
    cards = {m.group(1).strip().casefold() for m in map(_SECTION.match, lines(text)) if m}
    if cards != {CARD.casefold()}:
        raise ReaderError("this statement has a card other than POSB everyday, which isn't set up")
    stmt = None
    for s in lines(text):
        m = _PRINTED.search(s) or (stmt is None and _STMT_DATE.match(s))
        if m:
            stmt = (int(m.group(1)), m.group(2), int(m.group(3)))
            if _PRINTED.search(s):
                break
    if stmt is None:
        raise ReaderError("couldn't find the statement date")
    _, smon, syear = stmt
    smonth = iso("1", smon, syear)[5:7]

    opening = subtotal = None
    txns, cur, in_card = [], None, False
    for s in lines(text):
        if _SECTION.match(s):
            in_card = True
            continue
        if not in_card:
            continue
        m = re.match(rf"^PREVIOUS BALANCE ({AMT})( CR)?$", s, re.I)
        if m:
            opening = money(m.group(1)) * (-1 if m.group(2) else 1)
            continue
        m = re.match(rf"^SUB-TOTAL:? ({AMT})( CR)?$", s, re.I)
        if m:
            subtotal = money(m.group(1)) * (-1 if m.group(2) else 1)
            break
        m = _TXN.match(s)
        if m:
            day, mon = m.group(1), m.group(2)
            cur = [iso(day, mon, year_for(mon, int(smonth), syear)), m.group(3), [], money(m.group(4)),
                   "in" if m.group(5) else "out", ""]
            txns.append(cur)
            continue
        if _SKIP.match(s):
            continue
        f = _FOREIGN.match(s)
        if cur is not None and f and not cur[5]:
            cur[5] = f"{f.group(1).strip()} {f.group(2)}"
            continue
        if cur is not None:
            cur[2].append(s)

    if opening is None or subtotal is None:
        raise ReaderError("couldn't find the previous balance and the card's sub-total")
    out = [Txn(date=t[0], amount=t[3], direction=t[4], description=describe(t[1], t[2]),
               account=ACCOUNT, foreign=t[5]) for t in txns]
    return Statement(reader=NAME, account=ACCOUNT, txns=out, period=f"{syear:04d}-{smonth}",
                     opening_balance=opening, closing_balance=subtotal, balance_kind="card")
