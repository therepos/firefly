"""The container's loop: import every INTERVAL_MINUTES and message Telegram when there is news.

Quiet when nothing is new. Says when the token is missing or refused (at most once a day), and when
Firefly has been unreachable for three runs in a row. Never stops on an error; it tries again next run.
"""
import shutil
import time
import traceback
from datetime import datetime
from pathlib import Path

from .firefly import FireflyError
from .importer import Importer, firefly_token, token_rejected
from .notify import Telegram

PREFIX = "Bank statements: "


def log(msg):
    print(f"{datetime.now().isoformat(timespec='seconds')} {msg}", flush=True)


class Service:
    def __init__(self, env, settings):
        self.env, self.settings = env, settings
        self.tg = Telegram.from_env(env)
        self.unreachable = 0
        self.said = {}  # notice -> date it was last sent
        self.had_token = bool(firefly_token(env))

    def tell(self, text, once_a_day=None):
        if once_a_day:
            today = datetime.now().date().isoformat()
            if self.said.get(once_a_day) == today:
                return
            self.said[once_a_day] = today
        log(text.replace("\n", " | "))
        if self.tg and not self.tg.send(text):
            log("Telegram didn't take the message (check TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID).")

    def run_once(self):
        has = bool(firefly_token(self.env))
        if has and not self.had_token:
            self.tell(f"{PREFIX}connected to Firefly. Statements you drop in the folder go in from now on.")
        self.had_token = has
        try:
            cfg = self.settings(self.env)
        except (OSError, ValueError) as e:
            return self.tell(f"{PREFIX}its settings file couldn't be read ({e}).", once_a_day="config")
        try:
            res = Importer(cfg, self.env).run()
        except FireflyError as e:
            if e.status in (401, 403):
                if token_rejected(self.env):
                    log("Firefly refused the access token; asked the token helper for a new one.")
                    return None
                return self.tell(f"{PREFIX}Firefly refused the access token. Make a new one in Firefly "
                                 "(Options > Profile > OAuth > Personal Access Tokens) and put it in "
                                 "FIREFLY_TOKEN in the stack's environment variables.", once_a_day="token")
            self.unreachable += 1
            log(f"Firefly unreachable ({e}); run {self.unreachable} in a row.")
            if self.unreachable == 3:
                self.tell(f"{PREFIX}Firefly hasn't answered for 3 runs in a row. Statements wait in the "
                          "folder and go in once it's back.")
            return None
        except Exception:  # noqa: BLE001
            log(traceback.format_exc())
            return self.tell(f"{PREFIX}a run failed with an unexpected error; the container log has "
                             "the details. Files stay in the folder for the next run.", once_a_day="crash")
        self.unreachable = 0
        text = res.summary()
        if text:
            self.tell(text)
        else:
            log("Nothing new.")
        for line in res.log:
            log(line)
        return None


def adopt_merchants(env):
    """Copy a merchants.json dropped in the statements folder into the data folder, once.

    The list of shops you have paid is personal, so it never goes to GitHub: it lives in the data
    folder, which is backed up with the app. Dropping a copy next to the statements is how it gets there.
    """
    data = Path(env.get("DATA_DIR", "/data"))
    staged = Path(env.get("STATEMENTS_FOLDER", "/statements")) / "merchants.json"
    if (data / "merchants.json").exists() or not staged.is_file():
        return False
    try:
        data.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(staged, data / "merchants.json")
    except OSError as e:
        log(f"Couldn't copy merchants.json into the data folder ({e}).")
        return False
    log("Copied merchants.json from the statements folder into the data folder.")
    return True


def serve(env):
    from .__main__ import settings
    try:
        minutes = max(5, int(env.get("INTERVAL_MINUTES", "60")))
    except ValueError:
        minutes = 60
    adopt_merchants(env)
    svc = Service(env, settings)
    log(f"Started; checking the statements folder every {minutes} minutes.")
    while True:
        svc.run_once()
        # Until Firefly is connected, look again every minute so it starts soon after you sign up.
        waited = 0
        while waited < minutes * 60:
            time.sleep(60)
            waited += 60
            if not svc.had_token and firefly_token(env):
                break
