"""Pick a Firefly category for each spending or income line.

Order: your own past choices (learned from Firefly), then your list of known merchants
(merchants.json in the data folder, kept off GitHub), then keyword rules from the settings, then the
AI guess when it is switched on. Anything still unsure gets category None and the needs-review tag.
A merchant listed with no category is left for review without asking the AI.
Your own Firefly rules run after posting (apply_rules) and win over all of this.
"""
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path

from .textnorm import merchant_key

MERCHANTS_FILE = Path(os.environ.get("DATA_DIR", "/data")) / "merchants.json"
MIN_NAME = 4  # shorter names ("nk", "alp") match too much by accident


def _norm(text):
    return " ".join(re.sub(r"[^a-z0-9&]+", " ", (text or "").lower()).split())


class MerchantList:
    """Known merchant names (and their aliases) -> category, matched as whole words in the description."""

    def __init__(self, merchants=None, aliases=None):
        cats = dict(merchants or {})
        names = {}
        for name, cat in cats.items():
            names[_norm(name)] = (name, cat)
        for alias, target in (aliases or {}).items():
            if target in cats:
                names.setdefault(_norm(alias), (target, cats[target]))
        # longest names first so "amazon prime" wins over "amazon"
        self.names = sorted(((n, v) for n, v in names.items() if len(n.replace(" ", "")) >= MIN_NAME),
                            key=lambda x: -len(x[0]))

    @classmethod
    def load(cls, path=MERCHANTS_FILE):
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        return cls(data.get("merchants"), data.get("aliases"))

    def match(self, description):
        """(merchant name, category or None) or None when no known merchant is in the description."""
        d = f" {_norm(description)} "
        for n, v in self.names:
            if f" {n} " in d:
                return v
        return None


class Classifier:
    def __init__(self, cfg, learned=None, llm=None, merchants=None):
        self.merchants = merchants if merchants is not None else MerchantList.load()
        self.categories = list(cfg["categories"])
        self.income_categories = list(cfg.get("income_categories", []))
        self.rules = [(re.compile(r["match"], re.I), r["category"], r.get("direction"))
                      for r in cfg.get("keyword_rules", [])]
        self.learned = dict(learned or {})   # merchant_key -> category
        self.llm = llm
        self.min_confidence = float(cfg.get("llm_min_confidence", 0.7))

    def known(self, txn):
        key = merchant_key(txn.description)
        if key and key in self.learned:
            return self.learned[key], "learned"
        hit = self.merchants.match(txn.description)
        if hit:
            return hit[1], "merchant"   # category may be None: known merchant, left for review
        for rx, cat, direction in self.rules:
            if direction and direction != txn.direction:
                continue
            if rx.search(txn.description):
                return cat, "rule"
        return None, None

    def classify_all(self, txns):
        """Returns list of (category or None, source) in the same order as txns."""
        out = [self.known(t) for t in txns]
        todo = [i for i, (c, src) in enumerate(out) if c is None and src is None]
        if todo and self.llm:
            guesses = self.llm.guess([txns[i] for i in todo], self.categories, self.income_categories)
            for i, g in zip(todo, guesses):
                if g and g[0] and g[1] >= self.min_confidence:
                    out[i] = (g[0], "model")
        return out


class ChatModel:
    """Any OpenAI-compatible chat endpoint (OpenRouter by default). Only asked about lines nothing else could place."""

    def __init__(self, base_url, model, api_key="", timeout=120, batch=25):
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.model, self.key, self.timeout, self.batch = model, api_key, timeout, batch

    def guess(self, txns, categories, income_categories):
        out = []
        for i in range(0, len(txns), self.batch):
            out.extend(self._guess_batch(txns[i:i + self.batch], categories, income_categories))
        return out

    def _guess_batch(self, txns, categories, income_categories):
        lines = [f'{n}. {"IN" if t.direction == "in" else "OUT"} {t.amount} {t.currency} | {t.description}'
                 for n, t in enumerate(txns, 1)]
        prompt = (
            "You categorise Singapore bank and credit card statement lines for a personal budget.\n"
            "OUT lines are spending; pick from SPENDING categories. IN lines are money received; pick from "
            "INCOME categories (a refund from a shop is the shop's spending category).\n"
            f"SPENDING categories: {', '.join(categories)}\n"
            f"INCOME categories: {', '.join(income_categories)}\n"
            "If you can't tell, use null. Reply with JSON only: "
            '{"items":[{"n":1,"category":"...","confidence":0.0}]}\n\n' + "\n".join(lines))
        body = {"model": self.model, "temperature": 0, "max_tokens": 2000,
                "messages": [{"role": "user", "content": prompt}]}
        req = urllib.request.Request(self.url, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json",
                                              **({"Authorization": f"Bearer {self.key}"} if self.key else {})})
        allowed = set(categories) | set(income_categories)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                content = json.loads(r.read())["choices"][0]["message"]["content"]
            m = re.search(r"\{.*\}", content, re.S)
            items = json.loads(m.group(0))["items"] if m else []
        except (urllib.error.URLError, TimeoutError, OSError, ValueError, KeyError, IndexError, TypeError):
            return [None] * len(txns)
        res = [None] * len(txns)
        for it in items:
            try:
                n, cat, conf = int(it["n"]), it.get("category"), float(it.get("confidence", 0))
            except (KeyError, TypeError, ValueError):
                continue
            if 1 <= n <= len(txns) and cat in allowed:
                res[n - 1] = (cat, conf)
        return res


def learn_from_firefly(ff, tag, start, end, skip=("",)):
    """merchant_key -> category, from transactions this import created, as you have since left them."""
    learned = {}
    for group in ff.tagged_transactions(tag, start, end):
        for sp in group.get("attributes", {}).get("transactions", []):
            cat = sp.get("category_name")
            if not cat or cat in skip:
                continue
            key = merchant_key(sp.get("description", ""))
            if key:
                learned[key] = cat
    return learned
