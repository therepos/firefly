"""Reader tests on made-up statements (no real names, numbers or transactions).

Each statement is checked twice: as plain PDF text (single spaces) and as `pdftotext -layout`
text (amounts pushed into padded columns), since the readers must cope with either.
"""
import re
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from import_bankstatement.importer import check_statement  # noqa: E402
from import_bankstatement.readers import ReaderError, load_readers, pick_reader  # noqa: E402
from import_bankstatement.readers._common import year_for  # noqa: E402

TODAY = date(2027, 2, 15)

POSB = """Page 1 of 2
TEST PERSON
As at 31 Jan 2027
Details of Your POSB Everyday Savings Account Account No.: 000-00000-0
DATE DETAILS OF TRANSACTIONS WITHDRAWAL($) DEPOSIT($) BALANCE($)
Balance Brought Forward 1,000.00
31 Dec Funds Transfer 10.00
TOP-UP TO PAYLAH! :
TF000000000000000001
31 Dec Funds Transfer 15.00 1,005.00
MAXED OUT FROM PAYLAH! : EXAMPLE FRIEND
05 Jan Salary 2,000.00 3,005.00
EXAMPLE EMPLOYER PTE LTD
Balance Carried Forward 3,005.00
PDS_TEST_0001
Page 2 of 2
Details of Your POSB Everyday Savings Account Account No.: 000-00000-0
DATE DETAILS OF TRANSACTIONS WITHDRAWAL($) DEPOSIT($) BALANCE($)
Balance Brought Forward 3,005.00
10 Jan Bill Payment 1,234.56
DBSC-0000000000001234 : I-BANK
10 Jan FAST Collection 100.00 1,670.44
REF000000000001
26 Jan Standing Instruction 200.00 1,470.44
TO : OCBC-XX
26 Jan Cash Deposit Machine 50.00
0000000 ,EXAMPLE BRANCH
,
26 Jan Cash Withdrawal 50.00 1,470.44
0000,EXAMPLE ATM
31 Jan Interest Earned 0.05 1,470.49
Balance Carried Forward 1,470.49
Total 1,594.56 2,065.05
PDS_TEST_0002
"""

CARD = """Credit Cards
Statement of Account
STATEMENT DATE CREDIT LIMIT MINIMUM PAYMENT PAYMENT DUE DATE
23 Jan 2027 $10,000.00 $50.00 16 Feb 2027
POSB everyday CARD NO.: 0000 0000 0000 0000
PREVIOUS BALANCE 500.00
26 DEC BILL PAYMENT - DBS INTERNET/WIRELESS 500.00 CR
28 DEC EXAMPLE CAFE SINGAPORE SG 12.30
02 JAN EXAMPLE SHOP KUALA LUMPUR MYS 30.00
MALAYSIAN RINGGIT 95.00
05 JAN EXAMPLE HOTEL SHANGHAI CHN 250.00
YUAN RENMINBI 1325.50
06 JAN Example Store SG 12.30 CR
REF NO: 00000000000000000000001
SUB-TOTAL: 280.00
STATEMENT PRINTED ON 23 Jan 2027
"""

OCBC = """OCBC Bank
STATEMENT OF ACCOUNT
31 JAN 2027
STATEMENT SAVINGS
Account No. 000000000000
Transaction Value
Date Date Description Cheque Withdrawal Deposit Balance
BALANCE B/F 1,000.00
03 JAN 03 JAN LOAN PAYMENT 100.00 900.00
00000000000000
26 JAN 26 JAN IBG GIRO 200.00 1,100.00
TEST PERSON
SI FUNDS
01 FEB 31 JAN INTEREST CREDIT 0.05 1,100.05
BALANCE C/F 1,100.05
Total Withdrawals/Deposits 100.00 200.05
"""

# What `pdftotext -layout` really printed for a made-up statement in POSB's layout: every page
# repeats the heading, each time padded with a different number of spaces.
POSB_PDFTOTEXT = """                                                                                         Page 1 of 3
TEST PERSON
1 EXAMPLE ROAD
                                                                     As at 31 Oct 2026
Details of Your POSB Everyday Savings Account          Account No.: 000-00000-0
DATE            DETAILS OF TRANSACTIONS         WITHDRAWAL($)        DEPOSIT($)           BALANCE($)
                Balance Brought Forward                                                      5,000.00
02 Oct          Funds Transfer                          10.00                                4,990.00
                TOP-UP TO PAYLAH! :
05 Oct          Salary                                                  3,000.00              7,990.00
                EXAMPLE EMPLOYER PTE LTD
                Balance Carried Forward                                                       7,990.00
PDS_TEST_0001
\f                                                                                     Page 2 of 3
Details of Your POSB Everyday Savings Account      Account No.: 000-00000-0
DATE            DETAILS OF TRANSACTIONS          WITHDRAWAL($)         DEPOSIT($)     BALANCE($)
                Balance Brought Forward                                                  7,990.00
26 Oct          Standing Instruction                     200.00
                TO : OCBC-XX
26 Oct          Bill Payment                            1,500.00                          6,290.00
                DBSC-0000000000001234 : I-BANK
31 Oct          Interest Earned                                               0.10        6,290.10
                Balance Carried Forward                                                   6,290.10
PDS_TEST_0001
\f                                                                                    Page 3 of 3
Details of Your POSB Everyday Savings Account     Account No.: 000-00000-0
DATE            DETAILS OF TRANSACTIONS         WITHDRAWAL($)         DEPOSIT($)     BALANCE($)
                Balance Brought Forward                                                 6,290.10
                Total                                  1,710.00          3,000.10
                Balance Carried Forward                                                  6,290.10
PDS_TEST_0001
"""


def layout(text):
    """Roughly what `pdftotext -layout` gives: indented lines, amounts in padded columns."""
    return "\n".join("    " + re.sub(r" (?=\$?\d[\d,]*\.\d\d\b)", " " * 12, l) for l in text.splitlines())


def read(text, expect):
    readers = load_readers()
    r, why = pick_reader(readers, Path("statement.pdf"), text)
    assert r is not None and r.NAME == expect, (expect, why)
    st = r.parse(Path("statement.pdf"), text)
    check_statement(st, today=TODAY)
    return st


def rows(st):
    return [(t.date, t.direction, str(t.amount)) for t in st.txns]


def test_year_for():
    assert year_for("DEC", 1, 2027) == 2026
    assert year_for("JAN", 12, 2026) == 2027
    assert year_for("NOV", 10, 2026) == 2026
    assert year_for("SEP", 10, 2026) == 2026


def test_posb():
    for text in (POSB, layout(POSB)):
        st = read(text, "POSB Savings")
        assert (st.opening_balance, st.closing_balance) == (Decimal("1000.00"), Decimal("1470.49"))
        assert st.period == "2027-01", st.period
        assert rows(st) == [
            ("2026-12-31", "out", "10.00"), ("2026-12-31", "in", "15.00"), ("2027-01-05", "in", "2000.00"),
            ("2027-01-10", "out", "1234.56"), ("2027-01-10", "out", "100.00"), ("2027-01-26", "out", "200.00"),
            ("2027-01-26", "in", "50.00"), ("2027-01-26", "out", "50.00"), ("2027-01-31", "in", "0.05"),
        ], rows(st)
        d = [t.description for t in st.txns]
        assert d[0] == "Funds Transfer · TOP-UP TO PAYLAH!", d[0]
        assert "EXAMPLE EMPLOYER" in d[2] and "1234" in d[3] and "0000000000001234" not in d[3]
        assert d[6] == "Cash Deposit Machine · EXAMPLE BRANCH", d[6]


def vary_pages(text, gaps):
    """Each page padded differently, as `pdftotext -layout` does: the same words with more or fewer
    spaces between them (page headings included), which must still read as one account."""
    pages = text.split("Page ")
    out = [pages[0]]
    for n, page in enumerate(pages[1:]):
        g = " " * gaps[n % len(gaps)]
        page = page.replace("Savings Account Account No.: 000-00000-0",
                            f"Savings{g}Account{g}Account No.:{g}000-00000-0")
        page = page.replace("POSB Everyday", f"POSB{g}Everyday").replace("WITHDRAWAL($) DEPOSIT($)",
                                                                           f"WITHDRAWAL($){g}DEPOSIT($)")
        out.append(f"{' ' * gaps[n % len(gaps)]}Page " + page)
    return "".join(out)


def test_posb_pages_padded_differently():
    for text in (vary_pages(POSB, [1, 7]), vary_pages(POSB, [9, 2]), layout(vary_pages(POSB, [3, 14]))):
        st = read(text, "POSB Savings")
        assert len(st.txns) == 9 and st.closing_balance == Decimal("1470.49"), rows(st)
    # the account number spaced differently on one page is still the same account
    text = POSB.replace("Account No.: 000-00000-0\nDATE", "Account No.: 000 - 00000 - 0\nDATE", 1)
    assert text != POSB
    for t in (text, layout(text)):
        read(t, "POSB Savings")


def test_posb_pdftotext_layout():
    gaps = {len(l.split("Account No.")[0]) for l in POSB_PDFTOTEXT.splitlines() if l.startswith("Details of")}
    assert len(gaps) == 3, gaps                       # the same heading, padded three ways
    st = read(POSB_PDFTOTEXT, "POSB Savings")
    assert (st.opening_balance, st.closing_balance) == (Decimal("5000.00"), Decimal("6290.10"))
    assert rows(st) == [("2026-10-02", "out", "10.00"), ("2026-10-05", "in", "3000.00"),
                        ("2026-10-26", "out", "200.00"), ("2026-10-26", "out", "1500.00"),
                        ("2026-10-31", "in", "0.10")], rows(st)
    assert st.txns[2].description == "Standing Instruction · TO : OCBC-XX", st.txns[2].description


def test_posb_two_accounts_refused():
    two_names = POSB.replace("Page 2 of 2\nDetails of Your POSB Everyday Savings Account",
                             "Page 2 of 2\nDetails of Your POSB Other Savings Account")
    two_numbers = POSB.replace("Page 2 of 2\nDetails of Your POSB Everyday Savings Account Account No.: 000-00000-0",
                               "Page 2 of 2\nDetails of Your POSB Everyday Savings Account Account No.: 000-00000-1")
    for text in (two_names, two_numbers):
        assert text != POSB
        for t in (text, layout(text)):
            try:
                read(t, "POSB Savings")
            except ReaderError as e:
                assert "more than one account" in str(e), e
                continue
            raise AssertionError("two accounts in one file should be refused")


def test_headings_padded():
    """Card and OCBC statements with their key headings padded by the layout still read."""
    card = CARD.replace("POSB everyday CARD NO.:", "POSB   everyday      CARD NO.:").replace(
        "PREVIOUS BALANCE", "PREVIOUS     BALANCE").replace("Credit Cards", "Credit    Cards")
    for text in (card, layout(card)):
        assert len(read(text, "POSB Credit Card").txns) == 5
    ocbc = OCBC.replace("STATEMENT SAVINGS", "STATEMENT       SAVINGS").replace(
        "BALANCE B/F", "BALANCE    B/F").replace("Total Withdrawals/Deposits", "Total   Withdrawals/Deposits")
    for text in (ocbc, layout(ocbc)):
        assert len(read(text, "OCBC Savings").txns) == 3
    two = ocbc + ocbc.replace("Total   Withdrawals/Deposits", "Total      Withdrawals/Deposits")
    try:
        read(two, "OCBC Savings")
    except ReaderError as e:
        assert "more than one deposit account" in str(e), e
    else:
        raise AssertionError("two OCBC deposit accounts should be refused")


def test_posb_bad_total():
    try:
        read(POSB.replace("Total 1,594.56 2,065.05", "Total 1,594.56 2,065.06"), "POSB Savings")
    except ReaderError:
        return
    raise AssertionError("a wrong Total line should stop the import")


def test_card():
    for text in (CARD, layout(CARD)):
        st = read(text, "POSB Credit Card")
        assert st.balance_kind == "card"
        assert (st.opening_balance, st.closing_balance) == (Decimal("500.00"), Decimal("280.00"))
        assert rows(st) == [
            ("2026-12-26", "in", "500.00"), ("2026-12-28", "out", "12.30"), ("2027-01-02", "out", "30.00"),
            ("2027-01-05", "out", "250.00"), ("2027-01-06", "in", "12.30"),
        ], rows(st)
        assert st.txns[2].foreign == "MALAYSIAN RINGGIT 95.00", st.txns[2].foreign
        assert st.txns[3].foreign == "YUAN RENMINBI 1325.50", st.txns[3].foreign
        assert "RINGGIT" not in st.txns[2].description and "REF" not in st.txns[4].description


def test_ocbc():
    for text in (OCBC, layout(OCBC)):
        st = read(text, "OCBC Savings")
        assert (st.opening_balance, st.closing_balance) == (Decimal("1000.00"), Decimal("1100.05"))
        assert rows(st) == [("2027-01-03", "out", "100.00"), ("2027-01-26", "in", "200.00"),
                            ("2027-01-31", "in", "0.05")], rows(st)
        assert "SI FUNDS" in st.txns[1].description


def test_wrong_reader_not_picked():
    readers = load_readers()
    r, _ = pick_reader(readers, Path("x.pdf"), "Some other bank\nBALANCE 1.00\n")
    assert r is None


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    print("reader tests passed")
