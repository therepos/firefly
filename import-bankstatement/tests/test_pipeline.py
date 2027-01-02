"""Offline tests: fake reader + fake Firefly; touches nothing real."""
import contextlib
import copy
import io
import json
import os
import shutil
import sys
import tempfile
import types
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import import_bankstatement.readers as readers_pkg  # noqa: E402
from import_bankstatement import importer as imp_mod  # noqa: E402
from import_bankstatement.firefly import FireflyError  # noqa: E402
from import_bankstatement.model import Statement, Txn  # noqa: E402

TODAY = date(2026, 12, 13)

# A made-up list in the shape of merchants.json (the real one stays in the data folder, off GitHub).
SAMPLE_MERCHANTS = {
    "merchants": {"Benjamin Barker": "Apparel", "Amazon Prime": "Subscriptions", "Amazon": "Retail",
                  "7-Eleven": "Groceries", "ACRA": "Business", "SingPost": "Business",
                  "Squarespace": "Business"},
    "aliases": {"7 Eleven": "7-Eleven", "Sqsp": "Squarespace"},
}


def fake_reader(name, account, marker, kind="asset"):
    m = types.ModuleType(f"fake_{account}")
    m.NAME, m.ACCOUNT = name, account

    def detect(path, text):
        return text.startswith(marker)

    def parse(path, text):
        lines = [l.split(",") for l in text.splitlines()[1:] if l.strip()]
        st = Statement(reader=name, account=account, period="2026-11", balance_kind=kind)
        for row in lines:
            if row[0] == "OPEN":
                st.opening_balance = Decimal(row[1]); continue
            if row[0] == "CLOSE":
                st.closing_balance = Decimal(row[1]); continue
            if row[0] == "PERIOD":
                st.period = row[1]; continue
            d, desc, amt, direction = row
            st.txns.append(Txn(d, amt, direction, desc, account))
        return st
    m.detect, m.parse = detect, parse
    return m


class FakeFF:
    def __init__(self):
        self.accts = {}
        self.txns = []
        self.fail_next = None

    def accounts(self):
        return [{"id": i, "attributes": {"name": n}} for n, i in self.accts.items()]

    def create_account(self, name, role, currency="SGD", extra=None):
        self.accts[name] = str(len(self.accts) + 1)
        return {"id": self.accts[name]}

    def account(self, aid):
        name = {i: n for n, i in self.accts.items()}[aid]
        amount, day = getattr(self, "openings", {}).get(aid, (None, None))
        return {"id": aid, "attributes": {"name": name, "opening_balance": amount,
                                          "opening_balance_date": day and day + "T00:00:00+08:00"}}

    def set_opening_balance(self, aid, name, amount, day):
        assert self.accts[name] == aid
        self.openings = getattr(self, "openings", {})
        self.openings[aid] = (amount, day)

    def balance(self, name, on=None):
        """Like Firefly: the opening balance plus every transaction up to `on` (all when None)."""
        aid = self.accts[name]
        amount, day = getattr(self, "openings", {}).get(aid, (None, None))
        total = Decimal(amount) if amount and (on is None or day <= on) else Decimal(0)
        for t in self.txns:
            if on is not None and t["date"] > on:
                continue
            if t.get("source_id") == aid:
                total -= Decimal(t["amount"])
            if t.get("destination_id") == aid:
                total += Decimal(t["amount"])
        return total

    def balance_on(self, aid, day):
        return self.balance({i: n for n, i in self.accts.items()}[aid], day)

    def find_external_id(self, ext):
        return [t for t in self.txns if t["external_id"] == ext]

    def tagged_transactions(self, tag, start, end, limit=2000):
        return [{"attributes": {"transactions": [t]}} for t in self.txns if tag in t["tags"]]

    def store_transaction(self, split, apply_rules=True):
        if self.fail_next:
            e, self.fail_next = self.fail_next, None
            raise e
        self.txns.append(dict(split))
        return {}

    def about(self):
        return {"data": {"version": "test"}}

    def ensure_currency(self, code, make_primary_if_empty=False):
        self.currencies = getattr(self, "currencies", []) + [(code, make_primary_if_empty)]


def setup(tmp):
    cfg = json.loads((ROOT / "config.json").read_text())
    cfg["folder"] = str(tmp / "in")
    cfg["state_file"] = str(tmp / "state.json")
    cfg["model"] = {}
    (tmp / "in").mkdir()
    return cfg


def make_importer(cfg, ff, readers, dry=False, token="t"):
    i = imp_mod.Importer(cfg, {"FIREFLY_TOKEN": token} if token else {}, dry_run=dry, today=TODAY)
    i.readers = readers
    if ff is not None:
        i.connect = lambda: (setattr(i, "ff", ff), True)[1]
    return i


def test_all():
    tmp = Path(tempfile.mkdtemp())
    try:
        cfg = setup(tmp)
        savings = fake_reader("POSB Savings (test)", "posb_savings", "POSBTEST")
        card = fake_reader("POSB Card (test)", "posb_credit_card", "CARDTEST", kind="card")
        rds = [savings, card]
        ff = FakeFF()
        (tmp / "in" / "posb_nov.csv").write_text(
            "POSBTEST\nOPEN,1000.00\n"
            "2026-11-02,NTUC FAIRPRICE BEDOK,25.40,out\n"
            "2026-11-03,SALARY ACME PTE LTD,5000.00,in\n"
            "2026-11-05,POSB EVERYDAY CARD PAYMENT,300.00,out\n"
            "2026-11-06,NTUC FAIRPRICE BEDOK,25.40,out\n"
            "2026-11-07,MYSTERY SHOP 123,10.00,out\n"
            "CLOSE,5639.20\n")
        (tmp / "in" / "card_nov.csv").write_text(
            "CARDTEST\nOPEN,300.00\n"
            "2026-11-04,PAYMENT - THANK YOU,300.00,in\n"
            "2026-11-10,GRAB RIDE,15.00,out\n"
            "CLOSE,15.00\n")
        (tmp / "in" / "random.csv").write_text("hello\n")
        (tmp / "in" / "~$lock.csv").write_text("x")

        # 1. no token: one reminder, nothing posted
        r = make_importer(cfg, None, rds, token=None).run()
        assert "isn't connected yet" in r.summary() and not ff.txns, r.summary()
        r = make_importer(cfg, None, rds, token=None).run()
        assert r.summary() == "", "reminder must be once a day"

        # 2. dry run posts nothing
        r = make_importer(cfg, ff, rds, dry=True).run()
        assert not ff.txns and len(r.dry) == 6, len(r.dry)   # the card payment shows once, as in the real run

        # 3. real run
        r = make_importer(cfg, ff, rds).run()
        s = r.summary()
        types_ = [t["type"] for t in ff.txns]
        assert types_.count("transfer") == 1, types_            # card payment recorded once
        assert len(ff.txns) == 6, len(ff.txns)                   # 5 savings + 2 card - 1 duplicate transfer
        cats = {t["description"]: t.get("category_name") for t in ff.txns}
        assert cats["NTUC FAIRPRICE BEDOK"] == "Groceries"
        assert cats["SALARY ACME PTE LTD"] == "Salary"
        assert cats["GRAB RIDE"] == "Travel"
        mystery = [t for t in ff.txns if t["description"] == "MYSTERY SHOP 123"][0]
        assert "needs-review" in mystery["tags"] and "category_name" not in mystery
        assert len({t["external_id"] for t in ff.txns}) == 6    # two identical NTUC lines kept apart
        assert "random.csv wasn't imported" in s and "1 need a category" in s, s

        # 4. second run: silent, nothing added
        r = make_importer(cfg, ff, rds).run()
        assert r.summary() == "" and len(ff.txns) == 6, r.summary()

        # 5. overlapping re-download of the same statement under a new name: no duplicates
        (tmp / "in" / "posb_nov (1).csv").write_text((tmp / "in" / "posb_nov.csv").read_text() + "\n")
        r = make_importer(cfg, ff, rds).run()
        assert len(ff.txns) == 6 and "0 added" in r.summary(), r.summary()

        # 6. learning: you fix the mystery shop's category, next statement uses it
        mystery["category_name"] = "Retail"
        (tmp / "in" / "posb_dec.csv").write_text("POSBTEST\n2026-12-01,MYSTERY SHOP 999,12.00,out\n")
        make_importer(cfg, ff, rds).run()
        assert ff.txns[-1].get("category_name") == "Retail", ff.txns[-1]

        # 7. balances that don't add up: file refused, reported once
        (tmp / "in" / "bad.csv").write_text("POSBTEST\nOPEN,100\n2026-12-02,X,10,out\nCLOSE,95\n")
        n = len(ff.txns)
        r = make_importer(cfg, ff, rds).run()
        assert "don't add up" in r.summary() and len(ff.txns) == n, r.summary()
        assert make_importer(cfg, ff, rds).run().summary() == ""

        # 8. Firefly unreachable mid-file: error raised for the wrapper, file retried later
        (tmp / "in" / "posb_dec2.csv").write_text("POSBTEST\n2026-12-03,FAIRPRICE,5,out\n2026-12-04,FAIRPRICE,6,out\n")
        ff.fail_next = FireflyError("down")
        try:
            make_importer(cfg, ff, rds).run()
            raise AssertionError("expected FireflyError")
        except FireflyError:
            pass
        make_importer(cfg, ff, rds).run()
        assert sum(t["description"] == "FAIRPRICE" for t in ff.txns) == 2

        # 9. reader-set change retries unknown files
        other = fake_reader("Hello (test)", "ocbc_savings", "hello")
        r = make_importer(cfg, ff, rds + [other]).run()
        assert "no transactions" in r.summary(), r.summary()
        print("all tests passed")
    finally:
        shutil.rmtree(tmp)


def test_opening_balances():
    """Each account starts at its earliest statement's opening balance, so Firefly's balance is the bank's."""
    tmp = Path(tempfile.mkdtemp())
    try:
        cfg = setup(tmp)
        rds = [fake_reader("POSB Savings (test)", "posb_savings", "POSBTEST"),
               fake_reader("POSB Card (test)", "posb_credit_card", "CARDTEST", kind="card")]
        ff = FakeFF()
        folder = tmp / "in"
        sav, card = "POSB Savings", "POSB Credit Card"
        # Made-up statements. Savings run by calendar month; interest for October is posted on 1 Nov.
        # The card's statements run mid-month to mid-month. Card payments leave savings a day or two
        # before they reach the card. The savings October card payment (21 Oct) shows on the card's
        # November statement only, which arrives last.
        sav_oct = ("POSBTEST\nPERIOD,2026-10\nOPEN,1000.00\n"
                   "2026-10-05,SALARY ACME PTE LTD,3000.00,in\n"
                   "2026-10-21,POSB EVERYDAY CARD PAYMENT,200.00,out\n"
                   "2026-11-01,INTEREST CREDIT,1.00,in\n"
                   "CLOSE,3801.00\n")
        sav_nov = ("POSBTEST\nPERIOD,2026-11\nOPEN,3801.00\n"
                   "2026-11-21,POSB EVERYDAY CARD PAYMENT,150.00,out\n"
                   "2026-11-25,NTUC FAIRPRICE,50.00,out\n"
                   "CLOSE,3601.00\n")
        sav_dec = ("POSBTEST\nPERIOD,2026-12\nOPEN,3601.00\n"
                   "2026-12-03,SALARY ACME PTE LTD,3000.00,in\n"
                   "2026-12-04,PAYLAH TOP-UP,10.00,out\n"
                   "CLOSE,6591.00\n")
        card_nov = ("CARDTEST\nPERIOD,2026-11\nOPEN,580.00\n"
                    "2026-10-20,GRAB RIDE,20.00,out\n"
                    "2026-10-23,PAYMENT - THANK YOU,200.00,in\n"
                    "CLOSE,400.00\n")
        card_dec = ("CARDTEST\nPERIOD,2026-12\nOPEN,400.00\n"
                    "2026-11-18,GRAB RIDE,20.00,out\n"
                    "2026-11-22,PAYMENT - THANK YOU,150.00,in\n"
                    "2026-12-05,NTUC FAIRPRICE,30.00,out\n"
                    "CLOSE,300.00\n")

        def run():
            return make_importer(cfg, ff, rds).run()

        def opening(name):
            return getattr(ff, "openings", {}).get(ff.accts[name])

        # 1. Savings November and December, card December. File names don't sort by date.
        (folder / "z_savings_nov.csv").write_text(sav_nov)
        (folder / "a_savings_dec.csv").write_text(sav_dec)
        (folder / "card_dec.csv").write_text(card_dec)
        r = run()
        assert opening(sav) == ("3801.00", "2026-10-31"), opening(sav)      # the day before 1 Nov
        assert opening(card) == ("-400.00", "2026-11-17"), opening(card)    # owed: negative, before 18 Nov
        assert ff.balance(sav) == Decimal("6591.00") and ff.balance(card) == Decimal("-300.00")
        assert ff.balance(sav, "2026-11-30") == Decimal("3601.00")           # November's closing balance
        assert ff.balance(card, "2026-11-17") == Decimal("-400.00")
        assert "PayLah Wallet" in ff.accts and opening("PayLah Wallet") is None   # wallets: left alone
        assert "Opening balance of POSB Savings set to 3801.00 on 2026-10-31" in r.summary(), r.summary()
        assert run().summary() == ""                                           # nothing changed: quiet
        n = len(ff.txns)

        # 2. An older savings statement arrives later. Its card payment (21 Oct) is on no card statement
        # yet, and the card's December opening balance already counts it: it must not be counted twice.
        (folder / "savings_oct.csv").write_text(sav_oct)
        r = run()
        assert len(ff.txns) == n + 3
        assert opening(sav) == ("1000.00", "2026-09-30"), opening(sav)      # moved back with it
        assert ff.balance(sav) == Decimal("6591.00") and ff.balance(sav, "2026-10-31") == Decimal("3800.00")
        assert ff.balance(sav, "2026-11-01") == Decimal("3801.00")           # interest dated after the month
        assert opening(card) == ("-600.00", "2026-10-20"), opening(card)
        assert ff.balance(card) == Decimal("-300.00") and ff.balance(card, "2026-11-17") == Decimal("-400.00")
        assert "moved to 1000.00" in r.summary(), r.summary()

        # 3. The card's November statement: its payment on 23 Oct is the same transfer, recorded once.
        (folder / "card_nov.csv").write_text(card_nov)
        run()
        assert sum(t["type"] == "transfer" and t["amount"] == "200.00" for t in ff.txns) == 1
        assert opening(card) == ("-580.00", "2026-10-19"), opening(card)
        assert ff.balance(card) == Decimal("-300.00") and ff.balance(card, "2026-11-17") == Decimal("-400.00")
        # Each statement's closing balance, on the last day it covers (and today for the latest).
        for text, name, on in ((sav_oct, sav, "2026-11-01"), (sav_nov, sav, "2026-11-30"), (sav_dec, sav, None),
                               (card_nov, card, "2026-11-15"), (card_dec, card, None)):
            close = Decimal(text.split("CLOSE,")[1].split()[0])
            assert ff.balance(name, on) == close * (-1 if name == card else 1), (name, on)

        # 4. An install that imported before this existed: files done, no opening balances, no
        # statements kept in the state file. The next run sets them and adds no transaction.
        state = json.loads((tmp / "state.json").read_text())
        for rec in state["files"].values():
            rec.pop("statement")
        state.pop("opening")
        (tmp / "state.json").write_text(json.dumps(state))
        ff.openings = {}
        n = len(ff.txns)
        r = run()
        assert len(ff.txns) == n and opening(sav) == ("1000.00", "2026-09-30") \
            and opening(card) == ("-580.00", "2026-10-19"), (len(ff.txns), ff.openings)
        assert ff.balance(sav) == Decimal("6591.00") and ff.balance(card) == Decimal("-300.00")

        # 5. An opening balance you set yourself is never changed, even when an older statement arrives.
        ff.openings[ff.accts[sav]] = ("123.45", "2026-01-01")
        (folder / "savings_sep.csv").write_text("POSBTEST\nPERIOD,2026-09\nOPEN,900.00\n"
                                                "2026-09-10,SALARY ACME PTE LTD,100.00,in\nCLOSE,1000.00\n")
        r = run()
        assert opening(sav) == ("123.45", "2026-01-01"), opening(sav)
        assert "already has an opening balance you set" in r.summary(), r.summary()
        assert run().summary() == ""                                           # said once

        # 6. dry run: says what it would set and sets nothing
        state = json.loads((tmp / "state.json").read_text())
        state.pop("opening")
        (tmp / "state.json").write_text(json.dumps(state))
        ff.openings = {}
        r = make_importer(cfg, ff, rds, dry=True).run()
        assert ff.openings == {} and "would be set" in r.summary(), r.summary()
    finally:
        shutil.rmtree(tmp)


def test_categories():
    from import_bankstatement.classify import Classifier, MerchantList

    class NoModel:
        def guess(self, txns, *a):
            raise AssertionError("model must not be asked about " + ", ".join(t.description for t in txns))

    cfg = json.loads((ROOT / "config.json").read_text())
    merchants = MerchantList(SAMPLE_MERCHANTS["merchants"], SAMPLE_MERCHANTS["aliases"])
    clf = Classifier(cfg, {}, NoModel(), merchants)
    cases = {
        "BENJAMIN BARKER - ION SINGAPORE SG": "Apparel",       # known merchant
        "AMAZON PRIME SG": "Subscriptions",                     # longest name wins over Amazon
        "AMAZON MARKETPLACE SG": "Retail",
        "7-ELEVEN-CITYLINK MALL SINGAPORE": "Groceries",        # alias
        "NTUC INCOME INSURANCE": "Insurance",                   # not groceries
        "BUS/MRT 123456 SINGAPORE": "Travel",                   # old Transport is now Travel
        "ACRA BIZFILE": "Business",
        "CAROUSELL PTE LTD": "Other Expenses",                  # money out
        "SINGPOST": "Business",
        "SQSP* SQUARESPACE INC": "Business",
    }
    txns = [Txn("2026-11-01", "10", "out", d, "posb_credit_card") for d in cases]
    cin = clf.classify_all([Txn("2026-11-01", "10", "in", "CAROUSELL PTE LTD", "posb_savings")])
    assert cin[0][0] == "Other Income", cin
    got = [c for c, _ in clf.classify_all(txns)]
    for (d, want), g in zip(cases.items(), got):
        assert g == want, (d, g, want)
    allowed = set(cfg["categories"]) | set(cfg["income_categories"])
    real = Path(os.environ.get("MERCHANTS_FILE", ""))     # check your own list too: MERCHANTS_FILE=...
    if real.is_file():
        data = json.loads(real.read_text())
        bad = {c for c in data["merchants"].values() if c is not None} - allowed
        assert not bad, bad
    for r in cfg["keyword_rules"]:
        assert r["category"] in allowed, r


def test_container():
    """Container pieces: AI guess off by default, only statement files picked up, service messages."""
    from import_bankstatement.importer import ai_model, candidate_files
    from import_bankstatement import service as svc_mod
    assert ai_model({}) is None
    assert ai_model({"AI_GUESS": "on"}) is None                      # no model or key: stays off
    assert ai_model({"AI_MODEL": "x", "AI_API_KEY": "k"}) is None     # not switched on
    m = ai_model({"AI_GUESS": "on", "AI_MODEL": "x", "AI_API_KEY": "k"})
    assert m and m.url == "https://openrouter.ai/api/v1/chat/completions", m and m.url
    m = ai_model({"AI_GUESS": "on", "AI_MODEL": "x", "AI_API_KEY": "k", "AI_BASE_URL": "http://h:1/v1/"})
    assert m.url == "http://h:1/v1/chat/completions"

    tmp = Path(tempfile.mkdtemp())
    try:
        for n in ("a.pdf", "b.CSV", "c.xlsx", "INSTALL.md", "x.py", "cfg.json", ".hidden.pdf", "d.pdf.crdownload"):
            (tmp / n).write_text("x")
        (tmp / "sub").mkdir()
        got = sorted(p.name for p in candidate_files(tmp))
        assert got == ["a.pdf", "b.CSV", "c.xlsx"], got

        sent = []
        cfg = json.loads((ROOT / "config.json").read_text())
        cfg["folder"], cfg["state_file"] = str(tmp / "in"), str(tmp / "state.json")
        (tmp / "in").mkdir()

        class Boom:
            def __init__(self, *a, **k): pass
            def run(self): raise FireflyError("down", status=None)

        s = svc_mod.Service({}, lambda env: cfg)
        s.tell = lambda text, once_a_day=None: sent.append(text)
        real = svc_mod.Importer
        svc_mod.Importer = Boom
        try:
            for _ in range(4):
                s.run_once()
        finally:
            svc_mod.Importer = real
        assert len(sent) == 1 and "3 runs" in sent[0], sent
        sent.clear()
        s.run_once()                         # empty folder: quiet, and the outage count resets
        assert sent == [] and s.unreachable == 0

        env = {"DATA_DIR": str(tmp / "data"), "STATEMENTS_FOLDER": str(tmp / "in")}
        assert not svc_mod.adopt_merchants(env)                    # nothing staged
        (tmp / "in" / "merchants.json").write_text(json.dumps(SAMPLE_MERCHANTS))
        assert svc_mod.adopt_merchants(env)
        assert json.loads((tmp / "data" / "merchants.json").read_text()) == SAMPLE_MERCHANTS
        (tmp / "in" / "merchants.json").write_text("{}")
        assert not svc_mod.adopt_merchants(env)                    # never overwrites the data folder's copy

        # The Firefly token: FIREFLY_TOKEN wins, else the helper's file; a refused file token asks for a new one.
        from import_bankstatement.importer import firefly_token
        data = tmp / "data"
        env = {"DATA_DIR": str(data)}
        assert firefly_token(env) == ""
        (data / "firefly-token").write_text("file-token\n")
        assert firefly_token(env) == "file-token"
        assert firefly_token({**env, "FIREFLY_TOKEN": " env-token "}) == "env-token"

        class Refused(Boom):
            def run(self): raise FireflyError("no", status=401)

        sent.clear()
        s = svc_mod.Service(env, lambda env: cfg)
        s.tell = lambda text, once_a_day=None: sent.append(text)
        svc_mod.Importer = Refused
        try:
            s.run_once()
        finally:
            svc_mod.Importer = real
        assert sent == [] and (data / "firefly-token.rejected").exists(), sent
        assert firefly_token(env) == ""
        s.run_once()                                               # no token now: quiet, nothing to import
        assert not s.had_token
        (data / "firefly-token.rejected").unlink()                 # the helper made a new token
        (data / "firefly-token").write_text("new-token")
        s.run_once()
        assert len(sent) == 1 and "connected to Firefly" in sent[0], sent
        s.run_once()
        assert len(sent) == 1, sent                                # said once

        sent.clear()
        s = svc_mod.Service({"FIREFLY_TOKEN": "env-token", "DATA_DIR": str(data)}, lambda env: cfg)
        s.tell = lambda text, once_a_day=None: sent.append(text)
        svc_mod.Importer = Refused
        try:
            s.run_once()
        finally:
            svc_mod.Importer = real
        assert len(sent) == 1 and "refused the access token" in sent[0], sent
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_currency():
    from import_bankstatement.firefly import Firefly

    class Scripted(Firefly):
        def __init__(self, currencies, primary, txns):
            super().__init__("http://x", "t")
            self.cur, self.primary, self.txns, self.calls = currencies, primary, txns, []

        def _all(self, path, params=None, limit=500):
            assert path == "/currencies"
            return [{"attributes": {"code": c, "enabled": e}} for c, e in self.cur.items()]

        def _req(self, method, path, params=None, body=None):
            self.calls.append((method, path))
            if path == "/currencies/primary":
                return {"data": {"attributes": {"code": self.primary}}}
            if path == "/transactions":
                return {"meta": {"pagination": {"total": self.txns}}}
            return {}

    ff = Scripted({"EUR": True}, "EUR", 0)          # fresh Firefly: no SGD at all
    ff.ensure_currency("SGD", make_primary_if_empty=True)
    assert ("POST", "/currencies") in ff.calls and ("POST", "/currencies/SGD/primary") in ff.calls, ff.calls
    ff = Scripted({"EUR": True, "SGD": False}, "EUR", 5)   # in use: turn on, leave main currency alone
    ff.ensure_currency("SGD", make_primary_if_empty=True)
    assert ("POST", "/currencies/SGD/enable") in ff.calls, ff.calls
    assert ("POST", "/currencies/SGD/primary") not in ff.calls, ff.calls
    ff = Scripted({"SGD": True}, "SGD", 0)
    ff.ensure_currency("SGD", make_primary_if_empty=True)
    assert [c for c in ff.calls if c[0] == "POST"] == [], ff.calls
    print("currency tests passed")


def test_reader_update_retries_refused():
    """An update that changes a reader's code retries the files it refused, and only those."""
    tmp = Path(tempfile.mkdtemp())
    try:
        cfg = setup(tmp)
        code = tmp / "fixed_reader.py"
        code.write_text("# version 1: refuses the file\n")
        base = fake_reader("POSB Savings (test)", "posb_savings", "POSBTEST")
        fixed = fake_reader("Fixable (test)", "ocbc_savings", "FIXTEST")
        fixed.__file__ = str(code)
        real_parse = fixed.parse

        def parse(path, text):
            if "version 1" in code.read_text():
                raise imp_mod.ReaderError("this statement covers more than one account")
            return real_parse(path, text)
        fixed.parse = parse
        rds = [base, fixed]
        (tmp / "in" / "good.csv").write_text("POSBTEST\nOPEN,100.00\n2026-11-02,NTUC FAIRPRICE,10.00,out\nCLOSE,90.00\n")
        (tmp / "in" / "refused.csv").write_text("FIXTEST\nOPEN,50.00\n2026-11-03,SALARY ACME,20.00,in\nCLOSE,70.00\n")
        ff = FakeFF()
        read = []
        real_read = imp_mod.extract.read_text
        imp_mod.extract.read_text = lambda p: (read.append(p.name), real_read(p))[1]
        try:
            r = make_importer(cfg, ff, rds).run()
            assert "more than one account" in r.summary() and len(ff.txns) == 1, r.summary()
            sig = make_importer(cfg, ff, rds).readers_signature()
            assert sig == make_importer(cfg, ff, rds).readers_signature()      # stable between runs
            read.clear()
            assert make_importer(cfg, ff, rds).run().summary() == "" and read == []   # unchanged: not retried

            code.write_text("# version 2: fixed\n")                           # an update changes the reader
            assert make_importer(cfg, ff, rds).readers_signature() != sig
            r = make_importer(cfg, ff, rds).run()
            assert read == ["refused.csv"], read                                # the imported file isn't read again
            assert "1 added" in r.summary() and len(ff.txns) == 2, r.summary()
            assert [t["description"] for t in ff.txns].count("NTUC FAIRPRICE") == 1
            read.clear()
            code.write_text("# version 3\n")                                   # a later update: nothing retried
            assert make_importer(cfg, ff, rds).run().summary() == "" and read == [] and len(ff.txns) == 2
        finally:
            imp_mod.extract.read_text = real_read
    finally:
        shutil.rmtree(tmp)


def test_signature_follows_reader_code():
    """The real readers: the signature covers every module in readers/ (helpers too) and extraction."""
    from import_bankstatement import readers as pkg
    from import_bankstatement.importer import readers_signature
    real = pkg.load_readers()
    sig = readers_signature(real)
    assert all(r.__name__ in sig for r in real), sig
    tmp = Path(tempfile.mkdtemp())
    try:
        copy = tmp / "readers"
        shutil.copytree(Path(pkg.__file__).parent, copy, ignore=shutil.ignore_patterns("__pycache__"))
        real_file = pkg.__file__
        pkg.__file__ = str(copy / "__init__.py")
        try:
            assert readers_signature(real) == sig
            with (copy / "_common.py").open("a") as f:
                f.write("\n# a helper changed\n")
            assert readers_signature(real) != sig
        finally:
            pkg.__file__ = real_file
    finally:
        shutil.rmtree(tmp)


def _statement(marker, period, opening, lines, kind="asset"):
    """A made-up statement in the fake readers' format; the closing balance is worked out."""
    bal = Decimal(opening)
    rows = []
    for d, desc, amt, direction in lines:
        sign = 1 if (direction == "in") == (kind == "asset") else -1
        bal += sign * Decimal(amt)
        rows.append(f"{d},{desc},{amt},{direction}")
    return f"{marker}\nPERIOD,{period}\nOPEN,{opening}\n" + "\n".join(rows) + f"\nCLOSE,{bal:.2f}\n"


# Made-up statements. Two equal card payments a few days apart, seen on both statements; equal
# PayLah top-ups on the same day, a few days apart, and either side of the month end.
SAV_NOV = _statement("POSBTEST", "2026-11", "1000.00", [
    ("2026-11-03", "POSB EVERYDAY CARD PAYMENT", "100.00", "out"),
    ("2026-11-06", "POSB EVERYDAY CARD PAYMENT", "100.00", "out"),
    ("2026-11-10", "TOP-UP TO PAYLAH! : 1", "20.00", "out"),
    ("2026-11-10", "TOP-UP TO PAYLAH! : 1", "20.00", "out"),
    ("2026-11-14", "TOP-UP TO PAYLAH! : 1", "20.00", "out"),
    ("2026-11-28", "SALARY ACME PTE LTD", "2000.00", "in"),
    ("2026-11-30", "TOP-UP TO PAYLAH! : 1", "15.00", "out")])
SAV_DEC = _statement("POSBTEST", "2026-12", "2725.00", [
    ("2026-12-02", "TOP-UP TO PAYLAH! : 1", "15.00", "out"),
    ("2026-12-05", "NTUC FAIRPRICE", "30.00", "out")])
CARD_NOV = _statement("CARDTEST", "2026-11", "250.00", [
    ("2026-11-02", "GRAB RIDE", "50.00", "out"),
    ("2026-11-04", "PAYMENT - THANK YOU", "100.00", "in"),
    ("2026-11-07", "PAYMENT - THANK YOU", "100.00", "in"),
    ("2026-11-12", "NTUC FAIRPRICE", "40.00", "out")], kind="card")


def _pair_setup():
    tmp = Path(tempfile.mkdtemp())
    cfg = setup(tmp)
    rds = [fake_reader("POSB Savings (test)", "posb_savings", "POSBTEST"),
           fake_reader("POSB Card (test)", "posb_credit_card", "CARDTEST", kind="card")]
    return tmp, cfg, rds


def _transfers(ff):
    return sorted((t["date"], t["amount"], t["description"]) for t in ff.txns if t["type"] == "transfer")


WANT_TRANSFERS = [("2026-11-04", "100.00", "PAYMENT - THANK YOU"), ("2026-11-07", "100.00", "PAYMENT - THANK YOU"),
                  ("2026-11-10", "20.00", "TOP-UP TO PAYLAH! : 1"), ("2026-11-10", "20.00", "TOP-UP TO PAYLAH! : 1"),
                  ("2026-11-14", "20.00", "TOP-UP TO PAYLAH! : 1"), ("2026-11-30", "15.00", "TOP-UP TO PAYLAH! : 1"),
                  ("2026-12-02", "15.00", "TOP-UP TO PAYLAH! : 1")]


def _balances_right(ff):
    assert ff.balance("POSB Savings", "2026-11-30") == Decimal("2725.00"), ff.balance("POSB Savings", "2026-11-30")
    assert ff.balance("POSB Savings") == Decimal("2680.00"), ff.balance("POSB Savings")
    assert ff.balance("POSB Credit Card") == Decimal("-140.00"), ff.balance("POSB Credit Card")
    assert ff.balance("PayLah Wallet") == Decimal("90.00"), ff.balance("PayLah Wallet")


def test_transfer_pairs():
    """A transfer pairs only with the other account's side, one to one; equal top-ups all go in."""
    tmp, cfg, rds = _pair_setup()
    try:
        ff = FakeFF()
        folder = tmp / "in"
        # Out of order: December savings first, then the card, then November savings.
        (folder / "1.csv").write_text(SAV_DEC)
        assert make_importer(cfg, ff, rds).run().balances == []
        (folder / "2.csv").write_text(CARD_NOV)
        make_importer(cfg, ff, rds).run()
        (folder / "3.csv").write_text(SAV_NOV)
        r = make_importer(cfg, ff, rds).run()
        s = r.summary()
        # Card payments: 2 on each side, 2 transfers. The savings side came last, so the card's
        # lines are the ones in Firefly (dated when the card got the money). Top-ups: all 5.
        assert _transfers(ff) == WANT_TRANSFERS, _transfers(ff)
        _balances_right(ff)
        assert r.balances == [] and "latest statement ends at" not in s, s
        assert any("Balances match" in l for l in r.log), r.log
        state = json.loads((tmp / "state.json").read_text())
        paired = [t for t in state["transfers"] if t.get("pair")]
        assert len(paired) == 2 and {t["seen"] for t in paired} == {"posb_credit_card"}, state["transfers"]
        assert state["pairs"] == imp_mod.PAIRS

        # Nothing new: quiet. A re-download of the same statement adds nothing (same external_ids).
        assert make_importer(cfg, ff, rds).run().summary() == ""
        (folder / "3 (1).csv").write_text(SAV_NOV + "\n")
        (folder / "2 (1).csv").write_text(CARD_NOV + "\n")
        n = len(ff.txns)
        r = make_importer(cfg, ff, rds).run()
        assert len(ff.txns) == n and "0 added" in r.summary() and "latest statement ends at" not in r.summary(), r.summary()

        # Dry run of the same from scratch shows the same transfers.
        tmp2, cfg2, _ = _pair_setup()
        for name, text in (("1.csv", SAV_DEC), ("2.csv", CARD_NOV), ("3.csv", SAV_NOV)):
            (tmp2 / "in" / name).write_text(text)
        r = make_importer(cfg2, FakeFF(), rds, dry=True).run()
        assert sum(sp["type"] == "transfer" for _, sp in r.dry) == 7, r.dry
        shutil.rmtree(tmp2)
    finally:
        shutil.rmtree(tmp)


def _old_pair(self, lines, records):
    """How imports before pairing chose: any transfer with the same ends and amount within the
    window, even from the same account's statement, and any number of times."""
    seen = list(records)
    out = {}
    for i, l in enumerate(lines):
        for r in seen:
            if (r["from"], r["to"], Decimal(r["amount"])) == (l["from"], l["to"], Decimal(l["amount"])) and \
                    abs((date.fromisoformat(r["date"]) - date.fromisoformat(l["date"])).days) <= self.window:
                out[i] = dict(r)      # a copy: nothing is marked paired
                break
        else:
            seen.append(l)
    return out


def _old_install(tmp, cfg, rds, ff):
    """Import the three statements as the version before pairing did, and leave its state file."""
    real = imp_mod.TransferRules.pair
    imp_mod.TransferRules.pair = _old_pair
    try:
        for name, text in (("1.csv", SAV_DEC), ("2.csv", CARD_NOV), ("3.csv", SAV_NOV)):
            (tmp / "in" / name).write_text(text)
            make_importer(cfg, ff, rds).run()
    finally:
        imp_mod.TransferRules.pair = real
    state = json.loads((tmp / "state.json").read_text())
    state.pop("pairs")
    state["transfers"] = [{k: t[k] for k in ("from", "to", "amount", "date")} for t in state["transfers"]]
    for rec in state["files"].values():
        info = rec["statement"]
        for k in ("v", "closing", "last"):
            info.pop(k)
        info["transfers"] = [l[:4] for l in info["transfers"]]
    (tmp / "state.json").write_text(json.dumps(state))


def test_transfer_repair():
    """An install that dropped equal top-ups gets exactly those lines on its next run, once."""
    tmp, cfg, rds = _pair_setup()
    try:
        ff = FakeFF()
        _old_install(tmp, cfg, rds, ff)
        # The old way: one card payment and three top-ups were taken for repeats.
        assert len(_transfers(ff)) == 3, _transfers(ff)
        assert ff.balance("POSB Savings") != Decimal("2680.00")
        opening_before = dict(ff.openings)
        ff.txns[0]["category_name"] = "Retail"            # an edit you made in Firefly stays as it is
        before = [dict(t) for t in ff.txns]
        saved_ff, saved_state = copy.deepcopy(ff), (tmp / "state.json").read_text()

        r = make_importer(cfg, ff, rds).run()
        s = r.summary()
        assert ff.txns[:len(before)] == before                # nothing there changed
        assert _transfers(ff) == WANT_TRANSFERS, _transfers(ff)
        assert len(r.repaired) == 4 and "Added 4 transfers that earlier imports left out" in s, s
        _balances_right(ff)
        assert ff.openings == opening_before, (ff.openings, opening_before)
        assert r.balances == [] and "latest statement ends at" not in s, s
        n = len(ff.txns)
        assert make_importer(cfg, ff, rds).run().summary() == "" and len(ff.txns) == n     # once
        state = json.loads((tmp / "state.json").read_text())
        state.pop("pairs")                                     # even run again, it adds nothing
        (tmp / "state.json").write_text(json.dumps(state))
        assert make_importer(cfg, ff, rds).run().summary() == "" and len(ff.txns) == n

        # A transfer you deleted in Firefly isn't added back; the balance check says it's missing.
        ff = copy.deepcopy(saved_ff)
        (tmp / "state.json").write_text(saved_state)
        gone = [t for t in ff.txns if t["type"] == "transfer" and t["date"] == "2026-12-02"]
        ff.txns.remove(gone[0])
        r = make_importer(cfg, ff, rds).run()
        assert len(r.repaired) == 4 and not [t for t in ff.txns if t["date"] == "2026-12-02"], r.summary()
        assert [b[0] for b in r.balances] == ["POSB Savings"] and "15.00 apart" in r.summary(), r.summary()

        # Cut short after the first added line: the next run adds only the rest.
        ff = copy.deepcopy(saved_ff)
        (tmp / "state.json").write_text(saved_state)
        real_store = ff.store_transaction
        calls = []

        def store(split, apply_rules=True):
            if len(calls) == 1:
                raise FireflyError("down")
            calls.append(split)
            return real_store(split, apply_rules)
        ff.store_transaction = store
        try:
            make_importer(cfg, ff, rds).run()
            raise AssertionError("expected FireflyError")
        except FireflyError:
            pass
        ff.store_transaction = real_store
        r = make_importer(cfg, ff, rds).run()
        assert len(r.repaired) == 3 and _transfers(ff) == WANT_TRANSFERS, _transfers(ff)
        assert make_importer(cfg, ff, rds).run().summary() == ""
    finally:
        shutil.rmtree(tmp)


def test_balance_check():
    """After an import each account's balance in Firefly is compared with its latest statement."""
    from import_bankstatement import __main__ as cli
    tmp, cfg, rds = _pair_setup()
    try:
        ff = FakeFF()
        folder = tmp / "in"
        # The card payment leaves savings on 29 Nov and reaches the card on 1 Dec, on its next
        # statement: the card's November statement doesn't count it yet, Firefly does.
        (folder / "sav_nov.csv").write_text(_statement("POSBTEST", "2026-11", "500.00", [
            ("2026-11-05", "SALARY ACME PTE LTD", "1000.00", "in"),
            ("2026-11-29", "POSB EVERYDAY CARD PAYMENT", "80.00", "out")]))
        (folder / "card_nov.csv").write_text(_statement("CARDTEST", "2026-11", "80.00", [
            ("2026-11-10", "GRAB RIDE", "30.00", "out"),
            ("2026-11-30", "NTUC FAIRPRICE", "20.00", "out")], kind="card"))
        r = make_importer(cfg, ff, rds).run()
        assert r.balances == [] and len(r.log) == 1, (r.summary(), r.log)
        assert "POSB Credit Card -130.00 on 2026-11-30" in r.log[0] and "POSB Savings 1,420.00 on 2026-11-29" in r.log[0]
        (folder / "card_dec.csv").write_text(_statement("CARDTEST", "2026-12", "130.00", [
            ("2026-12-01", "PAYMENT - THANK YOU", "80.00", "in"),
            ("2026-12-10", "GRAB RIDE", "10.00", "out")], kind="card"))
        r = make_importer(cfg, ff, rds).run()
        assert r.balances == [] and "POSB Credit Card -60.00 on 2026-12-10" in r.log[0], (r.summary(), r.log)
        assert sum(t["type"] == "transfer" for t in ff.txns) == 1

        # Something added by hand in Firefly that the bank doesn't show: the next import says so.
        ff.txns.append({"type": "withdrawal", "date": "2026-11-15", "amount": "5.00", "source_id": ff.accts["POSB Savings"],
                        "external_id": "", "tags": [], "description": "CASH"})
        (folder / "sav_dec.csv").write_text(_statement("POSBTEST", "2026-12", "1420.00", [
            ("2026-12-03", "NTUC FAIRPRICE", "20.00", "out")]))
        r = make_importer(cfg, ff, rds).run()
        s = r.summary()
        assert [b[:4] for b in r.balances] == [("POSB Savings", "2026-12-03", Decimal("1395.00"), Decimal("1400.00"))], r.balances
        assert "POSB Savings is 1,395.00 in Firefly on 2026-12-03, but its latest statement ends at 1,400.00: " \
               "5.00 apart." in s, s
        assert make_importer(cfg, ff, rds).run().summary() == ""           # said after an import only

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            imp = make_importer(cfg, ff, rds)
            imp.connect()
            cli.balances(imp)
        text = out.getvalue()
        assert "Balance of POSB Savings: DIFFERS. Firefly has 1,395.00 on 2026-12-03, its latest statement 1,400.00" \
            in text and "Balance of POSB Credit Card: matches its latest statement, -60.00 on 2026-12-10" in text, text
    finally:
        shutil.rmtree(tmp)


if __name__ == "__main__":
    test_all()
    test_opening_balances()
    print("opening balance tests passed")
    test_transfer_pairs()
    test_transfer_repair()
    test_balance_check()
    print("transfer and balance tests passed")
    test_categories()
    print("category tests passed")
    test_container()
    test_currency()
    print("container tests passed")
    test_reader_update_retries_refused()
    test_signature_follows_reader_code()
    print("reader update tests passed")
