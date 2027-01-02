"""Command line (inside the container: `statements <command>`).

  import-bankstatement check     test the Firefly token, the AI guess (if on) and Telegram, list the readers,
                                 compare each account's balance with its latest statement
  import-bankstatement dry-run   show what the next run would add; touches neither Firefly nor the state file
  import-bankstatement run       import now, print the summary (no Telegram message)
  import-bankstatement serve     the container's own loop: import every INTERVAL_MINUTES, message Telegram
"""
import argparse
import json
import os
import sys
from pathlib import Path

from .importer import Importer, ai_model, load_config
from .readers import load_readers

PACKAGED_CONFIG = Path(__file__).resolve().parent.parent / "config.json"


def config_path(env=os.environ):
    """STATEMENTS_CONFIG, else /data/config.json if you put one there, else the built-in settings."""
    if env.get("STATEMENTS_CONFIG"):
        return Path(env["STATEMENTS_CONFIG"])
    own = Path(env.get("DATA_DIR", "/data")) / "config.json"
    return own if own.is_file() else PACKAGED_CONFIG


def settings(env=os.environ):
    cfg = load_config(config_path(env))
    if env.get("STATEMENTS_FOLDER"):
        cfg["folder"] = env["STATEMENTS_FOLDER"]
    if env.get("DATA_DIR"):
        cfg["state_file"] = str(Path(env["DATA_DIR"]) / "state.json")
    return cfg


def main(argv=None):
    ap = argparse.ArgumentParser(prog="import-bankstatement")
    ap.add_argument("command", nargs="?", default="run", choices=["run", "dry-run", "check", "serve"])
    a = ap.parse_args(argv)
    env = dict(os.environ)
    if a.command == "serve":
        from .service import serve
        return serve(env)
    cfg = settings(env)
    if a.command == "check":
        return check(cfg, env)
    dry = a.command == "dry-run"
    res = Importer(cfg, env, dry_run=dry).run()
    if dry:
        for name, split in res.dry:
            print(json.dumps({"file": name, **split}, ensure_ascii=False))
    text = res.summary()
    print(text or "Nothing new in the statements folder.")
    for line in res.log:
        print(line)
    return 0


def balances(imp):
    """Each account's balance in Firefly against its latest statement's closing balance."""
    from .importer import money
    report = imp.balance_report()
    if not report:
        print("Balances: nothing to compare yet (checked after the next import).")
    for name, day, have, want, kind, printed in report:
        owed = " (owed shows as minus)" if kind == "card" else ""
        moved = "" if want == printed else ", counting transfers the bank dates on another day"
        if have == want:
            print(f"Balance of {name}: matches its latest statement, {money(printed)} on {day}{owed}{moved}.")
        else:
            print(f"Balance of {name}: DIFFERS. Firefly has {money(have)} on {day}, its latest statement "
                  f"{money(printed)}{owed}: {money(abs(have - want))} apart{moved}.")


def check(cfg, env):
    from .notify import Telegram
    imp = Importer(cfg, env)
    print("Readers:", ", ".join(r.NAME for r in load_readers()) or "none yet")
    print("Statements folder:", cfg["folder"], "(found)" if Path(cfg["folder"]).is_dir() else "(MISSING)")
    import importlib.util
    import shutil
    pdf = [n for n, ok in (("pdftotext", shutil.which("pdftotext")),
                           ("pdfplumber", importlib.util.find_spec("pdfplumber")),
                           ("pypdf", importlib.util.find_spec("pypdf"))) if ok]
    print("PDF support:", ", ".join(pdf) if pdf else "NONE (PDF statements can't be read; CSV still works)")
    if not imp.connect():
        print("Firefly: not connected yet (no token). Create your account in Firefly; the "
              "token helper (firefly3-token) then connects the import by itself.")
    else:
        try:
            v = imp.ff.about()["data"].get("version")
            print(f"Firefly: connected (version {v}).")
            balances(imp)
        except Exception as e:  # noqa: BLE001
            print(f"Firefly: {e}")
    llm = ai_model(env)
    if not llm:
        print("AI guess: off (lines nothing else can place wait for you under the needs-review tag).")
    else:
        from .model import Txn
        cats = cfg["categories"]
        g = llm.guess([Txn("2026-01-01", "4.50", "out", "NTUC FAIRPRICE BUKIT", "x")], cats, cfg["income_categories"])
        print("AI guess:", f"on, answered ({g[0][0]})" if g and g[0] else "on, but no usable answer")
    tg = Telegram.from_env(env)
    print("Telegram:", "set" if tg else "not set (summaries go to the container log only)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
