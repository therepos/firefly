"""Minimal Firefly III API client (stdlib only)."""
import json
from decimal import Decimal
import urllib.error
import urllib.parse
import urllib.request


class FireflyError(Exception):
    def __init__(self, msg, status=None, body=None):
        super().__init__(msg)
        self.status = status
        self.body = body


class Firefly:
    def __init__(self, base_url, token, timeout=60):
        self.base = base_url.rstrip("/") + "/api/v1"
        self.token = token
        self.timeout = timeout

    # -- plumbing -------------------------------------------------------------
    def _req(self, method, path, params=None, body=None):
        url = self.base + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.api+json",
            "Content-Type": "application/json",
        })
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                raw = r.read()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            text = e.read().decode("utf-8", "replace")
            raise FireflyError(f"Firefly said HTTP {e.code} for {method} {path}", e.code, text) from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise FireflyError(f"couldn't reach Firefly at {self.base}: {e}") from None

    def _all(self, path, params=None, limit=500):
        params = dict(params or {})
        params.setdefault("limit", 100)
        page, out = 1, []
        while True:
            params["page"] = page
            res = self._req("GET", path, params)
            out.extend(res.get("data", []))
            pag = res.get("meta", {}).get("pagination", {})
            if page >= int(pag.get("total_pages", 1)) or len(out) >= limit:
                return out
            page += 1

    # -- currencies -------------------------------------------------------------
    NAMES = {"SGD": ("Singapore dollar", "S$"), "USD": ("US dollar", "US$"),
             "MYR": ("Malaysian ringgit", "RM")}

    def ensure_currency(self, code, make_primary_if_empty=False):
        """Fresh Firefly ships without SGD and with EUR as its main currency.
        Add or turn on the currency, and on an empty Firefly make it the main one."""
        found = None
        for c in self._all("/currencies", limit=1000):
            if c["attributes"]["code"] == code:
                found = c
                break
        if found is None:
            name, symbol = self.NAMES.get(code, (code, code))
            self._req("POST", "/currencies", body={"code": code, "name": name, "symbol": symbol,
                                                   "decimal_places": 2, "enabled": True})
        elif not found["attributes"].get("enabled"):
            self._req("POST", f"/currencies/{code}/enable")
        if make_primary_if_empty:
            primary = self._req("GET", "/currencies/primary").get("data", {}).get("attributes", {})
            if primary.get("code") != code:
                tx = self._req("GET", "/transactions", {"limit": 1})
                if not tx.get("meta", {}).get("pagination", {}).get("total", 0):
                    self._req("POST", f"/currencies/{code}/primary")

    # -- calls used by the importer --------------------------------------------
    def about(self):
        return self._req("GET", "/about")

    def accounts(self):
        return self._all("/accounts", {"type": "asset"}, limit=1000)

    def create_account(self, name, role, currency="SGD", extra=None):
        body = {"name": name, "type": "asset", "account_role": role, "currency_code": currency,
                "active": True, "include_net_worth": True}
        body.update(extra or {})
        return self._req("POST", "/accounts", body=body)["data"]

    def account(self, account_id):
        return self._req("GET", f"/accounts/{account_id}")["data"]

    def set_opening_balance(self, account_id, name, amount, day):
        """Signed in the account's own terms: a credit card that is owed money goes in negative."""
        body = {"name": name, "opening_balance": str(amount), "opening_balance_date": day}
        return self._req("PUT", f"/accounts/{account_id}", body=body)

    def balance_on(self, account_id, day):
        """The account's balance at the end of `day` (YYYY-MM-DD), in its own currency."""
        attrs = self._req("GET", f"/accounts/{account_id}", {"date": day})["data"]["attributes"]
        return Decimal(str(attrs.get("current_balance") or "0"))

    def find_external_id(self, external_id):
        q = f'external_id_is:"{external_id}"'
        res = self._req("GET", "/search/transactions", {"query": q, "limit": 5})
        return res.get("data", [])

    def tagged_transactions(self, tag, start, end, limit=2000):
        return self._all(f"/tags/{urllib.parse.quote(tag, safe='')}/transactions",
                         {"start": start, "end": end}, limit=limit)

    def store_transaction(self, split, apply_rules=True):
        body = {"error_if_duplicate_hash": True, "apply_rules": apply_rules, "fire_webhooks": False,
                "transactions": [split]}
        return self._req("POST", "/transactions", body=body)
