"""Statement readers: one module per bank or statement format.

To add a bank, drop a new module here that defines:

    NAME = "POSB Savings (CSV)"          # shown in Telegram summaries
    ACCOUNT = "posb_savings"             # key in config["accounts"]
    def detect(path, text) -> bool       # True only if this file is clearly this bank's statement
    def parse(path, text) -> Statement   # every transaction line, nothing else

Nothing else needs changing. Readers must never guess: if a line can't be read for sure,
raise ReaderError so the file is left for a person to look at.
"""
import importlib
import pkgutil

from ..model import Statement, Txn  # noqa: F401  (re-exported for reader modules)


class ReaderError(Exception):
    pass


def load_readers():
    mods = []
    for info in pkgutil.iter_modules(__path__):
        if info.name.startswith("_"):
            continue
        mod = importlib.import_module(f"{__name__}.{info.name}")
        if all(hasattr(mod, a) for a in ("NAME", "ACCOUNT", "detect", "parse")):
            mods.append(mod)
    return mods


def pick_reader(readers, path, text):
    hits = [r for r in readers if _safe_detect(r, path, text)]
    if len(hits) == 1:
        return hits[0], None
    if not hits:
        return None, "not recognised"
    return None, "matched more than one reader (" + ", ".join(r.NAME for r in hits) + ")"


def _safe_detect(reader, path, text):
    try:
        return bool(reader.detect(path, text))
    except Exception:
        return False
