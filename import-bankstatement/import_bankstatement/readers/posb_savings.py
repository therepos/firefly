"""POSB Everyday Savings: the monthly PDF statement (DBS/POSB deposit account layout).

Columns are DATE | DETAILS | WITHDRAWAL | DEPOSIT | BALANCE, but the balance is printed only
after the last line of a day, and plain PDF text loses which column an amount sat in. So each
run of lines between two printed balances is solved against the balance change, and the
statement's own Total line is checked at the end.
"""
import re

from . import ReaderError, Statement, Txn
from ._common import AMT, MON, MONTHS, describe, flat, iso, lines, money, solve_directions, year_for

NAME = "POSB Savings"
ACCOUNT = "posb_savings"

_TXN = re.compile(rf"^(\d{{2}}) ({MON}) (.+?) ({AMT})(?: ({AMT}))?$", re.I)
_AS_AT = re.compile(rf"\bAs at (\d{{1,2}}) ({MON}) (\d{{4}})\b", re.I)
_SKIP = re.compile(r"^(?:Page \d+ of \d+|DATE DETAILS OF TRANSACTIONS\b.*|PDS_\S+)$", re.I)
# Each page's heading: "Details of Your POSB Everyday Savings Account Account No.: 000-00000-0".
_HEAD = re.compile(r"Details of Your (.+?) Account No\.?\s*:?\s*(\d+(?:\s*-\s*\d+)*)?", re.I)

_IN = re.compile(r"incoming paynow|\bfrom:|^salary|interest earned|maxed out from paylah|cash deposit", re.I)
_OUT = re.compile(r"top-?up to paylah|\bto:|^bill payment|standing instruction|via giro|"
                  r"debit card transaction|point-of-sale|\bnets\b", re.I)


def detect(path, text):
    text = flat(text)
    return ("Details of Your POSB" in text and "WITHDRAWAL($)" in text
            and "DEPOSIT($)" in text and "BALANCE($)" in text)


def _hint(desc):
    if _IN.search(desc):
        return "in"
    if _OUT.search(desc):
        return "out"
    return None


def accounts(text):
    """The account names and numbers in the page headings, compared without spacing or case.

    Every page repeats the heading, padded differently by `pdftotext -layout`, so one account can
    come out with several spellings unless they are normalised first.
    """
    names, numbers = set(), set()
    for s in lines(text):
        m = _HEAD.search(s)
        if m:
            names.add(m.group(1).casefold())
            if m.group(2):
                numbers.add(re.sub(r"\D", "", m.group(2)))
    return names, numbers


def parse(path, text):
    names, numbers = accounts(text)
    if len(names) > 1 or len(numbers) > 1:
        raise ReaderError("this statement covers more than one account; only POSB Savings is set up")
    year = month = None
    opening = closing = last_bal = None
    totals = None
    rows = []        # [day, mon, head, details, amount, balance or None]
    group = []       # rows since the last printed balance
    cur = None

    def settle(balance):
        nonlocal last_bal, group
        if last_bal is None:
            raise ReaderError("a transaction came before the opening balance")
        dirs = solve_directions([g[4] for g in group], balance - last_bal,
                                [_hint(describe(g[2], g[3])) for g in group])
        for g, d in zip(group, dirs):
            g.append(d)
        group = []
        last_bal = balance

    for s in lines(text):
        m = _AS_AT.search(s)
        if m and year is None:
            year, month = int(m.group(3)), m.group(2)
            continue
        m = re.match(rf"^Balance Brought Forward ({AMT})$", s, re.I)
        if m:
            bal = money(m.group(1))
            if opening is None:
                opening = last_bal = bal
            elif group or bal != last_bal:
                raise ReaderError("a page's brought-forward balance doesn't follow the page before")
            cur = None
            continue
        m = re.match(rf"^Balance Carried Forward ({AMT})$", s, re.I)
        if m:
            settle(money(m.group(1)))
            closing = last_bal
            cur = None
            continue
        m = re.match(rf"^Total ({AMT}) ({AMT})$", s, re.I)
        if m:
            totals = (money(m.group(1)), money(m.group(2)))
            cur = None
            continue
        if _HEAD.search(s):
            cur = None
            continue
        m = _TXN.match(s)
        if m and opening is not None:
            cur = [m.group(1), m.group(2), m.group(3), [], money(m.group(4))]
            rows.append(cur)
            group.append(cur)
            if m.group(5):
                settle(money(m.group(5)))
            continue
        if _SKIP.match(s):
            cur = None
            continue
        if cur is not None:
            cur[3].append(s)

    if year is None:
        raise ReaderError("couldn't find the statement date")
    if opening is None or closing is None:
        raise ReaderError("couldn't find the opening and closing balances")
    if group:
        raise ReaderError("the last lines aren't followed by a balance")
    txns = [Txn(date=iso(r[0], r[1], year_for(r[1], MONTHS[month.upper()], year)), amount=r[4], direction=r[5],
                description=describe(r[2], r[3]), account=ACCOUNT) for r in rows]
    if totals is not None:
        out = sum((t.amount for t in txns if t.direction == "out"), 0)
        inn = sum((t.amount for t in txns if t.direction == "in"), 0)
        if (out, inn) != totals:
            raise ReaderError("the lines don't match the statement's Total line")
    return Statement(reader=NAME, account=ACCOUNT, txns=txns,
                     period=f"{year:04d}-{iso('1', month, year)[5:7]}",
                     opening_balance=opening, closing_balance=closing, balance_kind="asset")
