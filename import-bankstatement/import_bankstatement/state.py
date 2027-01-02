"""Small JSON state file: which files were done, transfers already recorded, notices sent."""
import json
import os
from pathlib import Path


class State:
    def __init__(self, path: Path):
        self.path = Path(path)
        try:
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.data = {}
        self.data.setdefault("files", {})        # sha256 -> {name, reader, added, skipped, at}
        self.data.setdefault("unknown", {})      # sha256 -> {name, reason, at}  (reported once)
        self.data.setdefault("transfers", [])    # [{from, to, amount, date, seen, id, pair}], see transfers.py
        self.data.setdefault("notices", {})

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=1, sort_keys=True), encoding="utf-8")
        os.replace(tmp, self.path)
