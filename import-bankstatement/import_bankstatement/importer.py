"""Core run: scan the folder, read new statements, post them to Firefly, summarise."""
import hashlib
import json
from collections import Counter
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from . import extract
from . import readers as readers_pkg
from .extract import PDF_TYPES, SHEET_TYPES, TEXT_TYPES
from .classify import ChatModel, Classifier, learn_from_firefly
from .firefly import Firefly, FireflyError
from . import opening
from .readers import ReaderError, load_readers, pick_reader
from .state import State
from .transfers import TransferRules, transfer_ends

IGNORE_PREFIXES = ("~$", ".", "_")
IGNORE_NAMES = {"thumbs.db", "desktop.ini"}
IGNORE_SUFFIXES = (".part", ".crdownload", ".tmp", ".download")
TAG = "import-bankstatement"
REVIEW_TAG = "needs-review"
STATEMENT_TYPES = TEXT_TYPES | PDF_TYPES | SHEET_TYPES


class Result:
    def __init__(self):
        self.files = []        # (name, reader, period, added, skipped, review)
        self.unknown = []      # (name, reason)
        self.problems = []     # (name, reason)
        self.dry = []          # (file, split) when dry-run
        self.openings = []     # (account name, amount, date, period, what) what: set, moved, left, would, refused <status>
        self.dry_run = False

    def summary(self):
        if not (self.files or self.unknown or self.problems or self.openings):
            return ""
        out = ["(Dry run: nothing was sent to Firefly.)"] if self.dry_run else []
        added = sum(f[3] for f in self.files)
        review = sum(f[5] for f in self.files)
        if self.files:
            out.append(f"Bank statements: added {added} transaction{'s' * (added != 1)} to Firefly "
                       f"from {len(self.files)} file{'s' * (len(self.files) != 1)}.")
            for name, reader, period, a, s, r in self.files:
                extra = f", {s} already there" if s else ""
                out.append(f"- {reader}{' ' + period if period else ''}: {a} added{extra} ({name})")
            if review:
                out.append(f"{review} need a category from you: in Firefly, open the tag '{REVIEW_TAG}'.")
        for name, amount, day, period, what in self.openings:
            if what.startswith("refused"):
                out.append(f"Couldn't set the opening balance of {name} to {amount} on {day}: Firefly "
                           f"said {what.split()[1]}. I'll try again when a statement changes it.")
            elif what == "left":
                out.append(f"{name} already has an opening balance you set in Firefly, so I left it. "
                           f"Its earliest statement ({period}) gives {amount} on {day}.")
            else:
                verb = {"set": "set", "moved": "moved", "would": "would be set"}[what]
                out.append(f"Opening balance of {name} {verb} to {amount} on {day}, from its earliest "
                           f"statement ({period}), so Firefly's balance matches the bank's.")
        for name, reason in self.problems:
            out.append(f"Couldn't import {name}: {reason}. I left the file where it is.")
        for name, reason in self.unknown:
            hint = "; a reader for that statement needs to be added" if reason == "not recognised" else ""
            out.append(f"{name} wasn't imported: {reason}. I left it where it is{hint}.")
        return "\n".join(out)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def candidate_files(folder: Path):
    for p in sorted(folder.iterdir()):
        n = p.name.lower()
        if not p.is_file() or p.name.startswith(IGNORE_PREFIXES) or n in IGNORE_NAMES or n.endswith(IGNORE_SUFFIXES):
            continue
        if p.suffix.lower() not in STATEMENT_TYPES:  # notes, scripts and the like are not statements
            continue
        yield p


def check_statement(st, today=None):
    today = today or date.today()
    if not st.txns:
        raise ReaderError("no transactions found in it")
    for t in st.txns:
        d = date.fromisoformat(t.date)
        if d > today + timedelta(days=2) or d < today - timedelta(days=366 * 3):
            raise ReaderError(f"a line has an unlikely date ({t.date})")
        if t.account != st.account:
            raise ReaderError("reader mixed two accounts in one file")
    if st.opening_balance is not None and st.closing_balance is not None:
        tin = sum((t.amount for t in st.txns if t.direction == "in"), Decimal(0))
        tout = sum((t.amount for t in st.txns if t.direction == "out"), Decimal(0))
        if st.balance_kind == "card":
            expect = st.opening_balance + tout - tin
        else:
            expect = st.opening_balance + tin - tout
        if expect != st.closing_balance:
            raise ReaderError(f"the lines don't add up to the statement's closing balance "
                              f"({expect} vs {st.closing_balance})")


def external_ids(txns):
    """Stable ids: the same line in an overlapping statement gets the same id."""
    seen = Counter()
    ids = []
    for t in txns:
        base = "|".join([t.account, t.date, str(t.amount), t.direction,
                         " ".join(t.description.lower().split())])
        seen[base] += 1
        ids.append("stmt:" + hashlib.sha1(f"{base}|{seen[base]}".encode()).hexdigest()[:24])
    return ids


def readers_signature(readers):
    """Reader names plus a hash of the code that reads a statement: every module in readers/
    (helpers such as _common.py included), each reader's own file, and the text extraction."""
    files = {f.name: f for f in Path(readers_pkg.__file__).parent.glob("*.py")}
    files.setdefault(Path(extract.__file__).name, Path(extract.__file__))
    for r in readers:
        if getattr(r, "__file__", None):
            files.setdefault(Path(r.__file__).name, Path(r.__file__))
    h = hashlib.sha256()
    for name, f in sorted(files.items()):
        h.update(name.encode() + b"\0")
        try:
            h.update(f.read_bytes())
        except OSError:
            pass
    names = ",".join(sorted(r.__name__ for r in readers))
    return f"{names}@{h.hexdigest()[:16]}"


TOKEN_FILE = "firefly-token"        # written by the stack's token helper
REJECTED_FILE = "firefly-token.rejected"
NO_TOKEN = ("Firefly isn't connected yet. Open Firefly and create your account; the import connects "
            "by itself a few minutes later")


def firefly_token(env):
    """The Firefly access token: FIREFLY_TOKEN if set, else the one the stack's helper made.

    The helper (service token, container firefly3-token, in docker-compose.yml) makes a personal access token for the
    first Firefly user once that user exists, and writes it to the data folder.
    """
    token = env.get("FIREFLY_TOKEN", "").strip()
    if token:
        return token
    if (Path(env.get("DATA_DIR", "/data")) / REJECTED_FILE).exists():
        return ""
    try:
        return (Path(env.get("DATA_DIR", "/data")) / TOKEN_FILE).read_text().strip()
    except OSError:
        return ""


def token_rejected(env):
    """Ask the helper for a new token. True if it can make one (the token came from its file)."""
    if env.get("FIREFLY_TOKEN", "").strip():
        return False
    try:
        (Path(env.get("DATA_DIR", "/data")) / REJECTED_FILE).write_text("rejected\n")
        return True
    except OSError:
        return False


class Importer:
    def __init__(self, cfg, env, dry_run=False, today=None):
        self.cfg = cfg
        self.env = env
        self.dry = dry_run
        self.today = today
        self.folder = Path(cfg["folder"])
        self.state = State(Path(cfg["state_file"]))
        self.readers = load_readers()
        self.xfer = TransferRules(cfg)
        self.ff = None
        self.acct_ids = {}
        self.currencies = set()

    # ---------------------------------------------------------------- setup --
    def readers_signature(self):
        """Which readers there are and what their code is, so an update that changes a reader, a
        helper or the text extraction tries refused files again. Imported files are never retried.
        """
        return readers_signature(self.readers)

    def connect(self):
        token = firefly_token(self.env)
        if not token:
            return False
        self.ff = Firefly(self.env.get("FIREFLY_URL") or self.cfg["firefly_url"], token)
        return True

    def currency(self, code, primary=False):
        if self.dry or not code or code in self.currencies:
            return
        self.ff.ensure_currency(code, make_primary_if_empty=primary)
        self.currencies.add(code)

    def account_id(self, key):
        if key in self.acct_ids:
            return self.acct_ids[key]
        spec = self.cfg["accounts"][key]
        if self.dry:
            self.acct_ids[key] = f"<{spec['name']}>"
            return self.acct_ids[key]
        if not getattr(self, "_existing", None):
            self._existing = {a["attributes"]["name"]: a["id"] for a in self.ff.accounts()}
        if spec["name"] not in self._existing:
            self.currency(spec.get("currency", "SGD"), primary=True)
            acc = self.ff.create_account(spec["name"], spec.get("role", "defaultAsset"),
                                         spec.get("currency", "SGD"), spec.get("extra"))
            self._existing[spec["name"]] = acc["id"]
        self.acct_ids[key] = self._existing[spec["name"]]
        return self.acct_ids[key]

    def classifier(self):
        learned = {}
        if self.ff:
            end = (self.today or date.today()).isoformat()
            start = ((self.today or date.today()) - timedelta(days=400)).isoformat()
            try:
                learned = learn_from_firefly(self.ff, TAG, start, end)
            except FireflyError:
                learned = {}
        return Classifier(self.cfg, learned, ai_model(self.env))

    # ------------------------------------------------------------------ run --
    def run(self):
        res = Result()
        res.dry_run = self.dry
        if not self.folder.is_dir():
            res.problems.append((str(self.folder), "the statements folder is missing"))
            return res
        files = [p for p in candidate_files(self.folder)]
        sig = self.readers_signature()
        new, found = [], {}
        for p in files:
            h = sha256(p)
            found[h] = p
            if h in self.state.data["files"]:
                continue
            unk = self.state.data["unknown"].get(h)
            if unk and unk.get("readers") == sig:
                continue
            new.append((p, h))
        if not new:
            self.openings(res, found)
            return res
        if not self.dry and not self.connect():
            # Inactive until the Firefly token is added: remind at most once a day.
            last = self.state.data["notices"].get("no_token")
            now = datetime.now().isoformat(timespec="minutes")
            if not last or last[:10] != now[:10]:
                self.state.data["notices"]["no_token"] = now
                self.state.save()
                res.problems.append((f"{len(new)} statement file(s)",
                                     NO_TOKEN))
            return res
        clf = None
        for p, h in new:
            try:
                text = extract.read_text(p)
            except extract.ExtractError as e:
                self._unknown(res, p, h, str(e).split(": ", 1)[-1], sig)
                continue
            reader, why = pick_reader(self.readers, p, text)
            if not reader:
                self._unknown(res, p, h, why, sig)
                continue
            try:
                st = reader.parse(p, text)
                check_statement(st, self.today)
            except ReaderError as e:
                self._problem(res, p, h, str(e), sig)
                continue
            except Exception as e:  # a reader bug must never import half-read data
                self._problem(res, p, h, f"the {reader.NAME} reader failed ({type(e).__name__})", sig)
                continue
            clf = clf or self.classifier()
            try:
                added, skipped, review = self._post_statement(p, st, clf, res)
            except FireflyError as e:
                if e.status is None or e.status in (401, 403) or e.status >= 500:
                    if not self.dry:
                        self.state.save()
                    raise  # outage or bad token: the service decides how loudly to say so
                # Firefly rejected the data itself: lines already added stay (their ids stop
                # repeats), the file is retried after a reader change, and you hear once.
                self._problem(res, p, h, f"Firefly refused a line ({e.status}): {(e.body or '')[:160]}", sig)
                continue
            self.state.data["files"][h] = {"name": p.name, "reader": reader.NAME, "added": added,
                                           "skipped": skipped, "at": datetime.now().isoformat(timespec="seconds"),
                                           "statement": opening.statement_info(st, self.xfer)}
            self.state.data["unknown"].pop(h, None)
            res.files.append((p.name, reader.NAME, st.period, added, skipped, review))
        self.openings(res, found)
        if not self.dry:
            self.state.save()
        return res

    # ------------------------------------------------------ opening balances --
    def _statement_info(self, path):
        """Read a file that was imported before statements were kept in the state file."""
        try:
            text = extract.read_text(path)
            reader, _ = pick_reader(self.readers, path, text)
            if not reader:
                return None
            st = reader.parse(path, text)
            return opening.statement_info(st, self.xfer) if st.txns else None
        except Exception:  # noqa: BLE001  an unreadable old file just doesn't count
            return None

    def openings(self, res, found):
        """Set each statement account's opening balance from its earliest statement.

        Runs every time, so an install that imported before this existed is corrected on its next run,
        and an older statement added later moves the opening balance back. Firefly is only asked when the
        answer changed. An opening balance you set yourself in Firefly is never changed: only one that
        is missing, or that this import set itself (kept in the state file), is.
        """
        done = self.state.data["files"]
        for h, rec in done.items():
            if "statement" not in rec and h in found:
                rec["statement"] = self._statement_info(found[h])
        want = opening.plan([r.get("statement") for r in done.values()], self.state.data["transfers"],
                            self.xfer.window)
        kept = self.state.data.setdefault("opening", {})
        todo = {a: w for a, w in want.items()
                if a in self.cfg["accounts"] and kept.get(a, {}).get("want") != [w["amount"], w["date"]]}
        if not todo:
            return
        if self.dry:
            for a, w in sorted(todo.items()):
                res.openings.append((self.cfg["accounts"][a]["name"], w["amount"], w["date"], w["period"], "would"))
            return
        if self.ff is None and not self.connect():
            self.state.save()
            return
        for a, w in sorted(todo.items()):
            name = self.cfg["accounts"][a]["name"]
            mine = kept.get(a, {}).get("set")
            try:
                attrs = self.ff.account(self.account_id(a))["attributes"]
                if opening.same(attrs, w["amount"], w["date"]):
                    what = None
                elif opening.is_unset(attrs) or (mine and opening.same(attrs, *mine)):
                    self.ff.set_opening_balance(self.account_id(a), attrs["name"], w["amount"], w["date"])
                    what = "moved" if mine else "set"
                else:
                    kept[a] = {"want": [w["amount"], w["date"]], "set": mine}
                    res.openings.append((name, w["amount"], w["date"], w["period"], "left"))
                    continue
            except FireflyError as e:
                if e.status is None or e.status in (401, 403) or e.status >= 500:
                    self.state.save()
                    raise
                kept[a] = {"want": [w["amount"], w["date"]], "set": mine}
                res.openings.append((name, w["amount"], w["date"], w["period"], f"refused {e.status}"))
                continue
            kept[a] = {"want": [w["amount"], w["date"]], "set": [w["amount"], w["date"]]}
            if what:
                res.openings.append((name, w["amount"], w["date"], w["period"], what))
        self.state.save()

    def _problem(self, res, p, h, reason, sig):
        prev = self.state.data["unknown"].get(h)
        if not prev or prev.get("reason") != reason:
            res.problems.append((p.name, reason))
        self.state.data["unknown"][h] = {"name": p.name, "reason": reason, "readers": sig, "problem": True,
                                         "at": datetime.now().isoformat(timespec="seconds")}

    def _unknown(self, res, p, h, reason, sig):
        prev = self.state.data["unknown"].get(h)
        if not prev or prev.get("reason") != reason:
            res.unknown.append((p.name, reason))
        self.state.data["unknown"][h] = {"name": p.name, "reason": reason, "readers": sig,
                                         "at": datetime.now().isoformat(timespec="seconds")}

    def _post_statement(self, path, st, clf, res):
        ids = external_ids(st.txns)
        plain = [(t, i) for t, i in zip(st.txns, ids) if not self.xfer.other_side(t)]
        cats = dict(zip([i for _, i in plain], clf.classify_all([t for t, _ in plain])))
        added = skipped = review = 0
        pending_transfers = []
        for t, ext in zip(st.txns, ids):
            other = self.xfer.other_side(t)
            split = {"date": t.date, "amount": str(t.amount), "description": t.description[:255],
                     "currency_code": t.currency, "external_id": ext, "tags": [TAG],
                     "notes": f"From statement file {path.name}" + (f"\nOriginal amount: {t.foreign}" if t.foreign else "")}
            if other:
                src, dst = transfer_ends(t, other)
                if self.xfer.already_recorded(self.state.data["transfers"] + pending_transfers,
                                              src, dst, t.amount, t.date):
                    skipped += 1
                    continue
                split.update(type="transfer", source_id=self.account_id(src), destination_id=self.account_id(dst))
            else:
                cat, _src = cats.get(ext, (None, None))
                if cat:
                    split["category_name"] = cat
                else:
                    split["tags"].append(REVIEW_TAG)
                acct = self.account_id(t.account)
                if t.direction == "out":
                    split.update(type="withdrawal", source_id=acct, destination_name=t.description[:255])
                else:
                    split.update(type="deposit", source_name=t.description[:255], destination_id=acct)
            if self.dry:
                res.dry.append((path.name, split))
                added += 1
                review += REVIEW_TAG in split["tags"]
                if other:
                    pending_transfers.append({"from": src, "to": dst, "amount": str(t.amount), "date": t.date})
                continue
            self.currency(split.get("currency_code"))
            if self.ff.find_external_id(ext):
                skipped += 1
                continue
            try:
                self.ff.store_transaction(split, apply_rules=True)
            except FireflyError as e:
                if e.status == 422 and e.body and "uplicate" in e.body:
                    skipped += 1
                    continue
                raise
            added += 1
            review += REVIEW_TAG in split["tags"]
            if other:
                rec = {"from": src, "to": dst, "amount": str(t.amount), "date": t.date}
                self.state.data["transfers"].append(rec)
                self.state.save()  # save as we go so a crash can't double-post a transfer
        return added, skipped, review


def load_config(path: Path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_env(env_file: Path, base=None):
    env = dict(base or {})
    try:
        for line in Path(env_file).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip().removeprefix("export ").strip()
            if k not in env:
                env[k] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    return env


def ai_model(env):
    """The optional AI category guess. Off unless AI_GUESS=on and a model and key are set.

    Any OpenAI-compatible endpoint works; the default is OpenRouter.
    """
    if str(env.get("AI_GUESS", "off")).strip().lower() not in ("on", "1", "yes", "true"):
        return None
    model, key = env.get("AI_MODEL", "").strip(), env.get("AI_API_KEY", "").strip()
    if not model or not key:
        return None
    return ChatModel(env.get("AI_BASE_URL", "").strip() or "https://openrouter.ai/api/v1", model, key)
