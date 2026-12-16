"""Roblox web API client for one logged-in account (endpoints from Roblox's published OpenAPI docs)."""
import base64
import json
import threading
import time
from datetime import datetime

import requests

import twostep

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"


class RobloxError(Exception):
    def __init__(self, message, status=None, errors=()):
        super().__init__(message)
        self.status = status  # HTTP status code, when Roblox answered with an error
        self.errors = errors  # ... and the errors it listed: [{code, message, field, fieldData}]


class VerificationRequired(RobloxError):
    """Roblox asked for 2-step verification. RoliTrade does not solve these automatically."""


class CodeRejected(VerificationRequired):
    """Roblox turned down the 2-step code it was given. media: 'authenticator', 'email' or 'sms'."""

    def __init__(self, message, media):
        super().__init__(message)
        self.media = media


class RobloxBusy(RobloxError):
    """Roblox kept answering with server errors or rate limits: an outage, not a problem with the account."""


class RateLimited(RobloxError):
    """429 on a request made with retry_429=False (e.g. the daily trade cap on send)."""


def _instance(inst, item):
    """One collectible copy, from a tradableItems instance (item = its parent row) or a trade's item."""
    target = inst.get("itemTarget") or item.get("itemTarget") or {}
    return {
        "ciid": inst["collectibleItemInstanceId"],
        "asset_id": str(target.get("targetId")),
        "name": inst.get("itemName") or item.get("itemName"),
        "serial": inst.get("serialNumber"),
        "on_hold": bool(inst.get("isOnHold")),
    }


def thumbnails(asset_ids=(), user_ids=()):
    """{('asset'|'user', id): image url} from the public thumbnails API. Missing ones are left out."""
    out = {}
    for kind, ids, url, size in (("asset", list(asset_ids), "https://thumbnails.roblox.com/v1/assets", "110x110"),
                                 ("user", list(user_ids), "https://thumbnails.roblox.com/v1/users/avatar-headshot", "60x60")):
        key = "assetIds" if kind == "asset" else "userIds"
        for i in range(0, len(ids), 100):
            try:
                r = requests.get(url, params={key: ",".join(map(str, ids[i:i + 100])), "size": size,
                                              "format": "Png"}, timeout=10)
                r.raise_for_status()
            except requests.RequestException:
                continue
            for d in r.json().get("data", []):
                if d.get("state") == "Completed" and d.get("imageUrl"):
                    out[(kind, str(d["targetId"]))] = d["imageUrl"]
    return out


# 2-step methods a code can answer. Roblox's docs say numbers, but the live API sends names ("Authenticator").
MEDIA = {0: "email", 1: "sms", 2: "authenticator", "email": "email", "sms": "sms", "authenticator": "authenticator"}


def _media(value):
    return MEDIA.get(value.lower() if isinstance(value, str) else value)


# One 2-step challenge per account at a time: an account's two threads each get their own challenge, and each
# needs its own code (an emailed code only fits the challenge it was sent for; an authenticator code works once).
_TWO_STEP_LOCKS = {}  # user id -> RLock


class RobloxClient:
    def __init__(self, cookie, code_source=None):
        """code_source(media) -> code or None answers 2-step challenges on actions; media is 'authenticator',
        'email' or 'sms' (authenticator is used whenever the account has it). Without one, a challenge
        raises VerificationRequired."""
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": UA, "Accept": "application/json"})
        if cookie:  # None: a logged-out client, for public data like item sales
            self.s.cookies.set(".ROBLOSECURITY", cookie, domain=".roblox.com")
        self.user_id = None
        self.name = None
        self.code_source = code_source

    def _request(self, method, url, retry_429=True, retry_5xx=True, **kw):
        solved = False
        for attempt in range(6):
            r = self.s.request(method, url, timeout=30, **kw)
            if "Age" not in r.headers:  # a cached answer carries the time it was first made
                twostep.saw_server_date(r.headers.get("Date"))
            if r.status_code == 403 and "x-csrf-token" in r.headers and method != "GET":
                if self.s.headers.get("X-CSRF-TOKEN") != r.headers["x-csrf-token"]:
                    self.s.headers["X-CSRF-TOKEN"] = r.headers["x-csrf-token"]
                    continue
            ctype = r.headers.get("rblx-challenge-type")
            if ctype:
                if ctype == "twostepverification" and self.code_source and not solved:
                    kw["headers"] = {**(kw.get("headers") or {}), **self._solve_two_step(r.headers)}
                    solved = True
                    continue
                raise VerificationRequired(f"Roblox asked for '{ctype}' verification on {method} {url}")
            if r.status_code == 429 and not retry_429:
                raise RateLimited(f"{method} {url} -> 429: {r.text[:300]}")
            if r.status_code == 429 or (r.status_code >= 500 and retry_5xx):
                if attempt < 5:  # no point sleeping after the last try
                    time.sleep(min(60, 5 * 2 ** attempt))
                continue
            if r.status_code == 401:
                raise RobloxError("Cookie is invalid or expired. Sign in again on the Accounts page.")
            if not r.ok:
                try:
                    errors = [e for e in r.json()["errors"] if isinstance(e, dict)]
                except (ValueError, KeyError, TypeError):
                    errors = []
                raise RobloxError(f"{method} {url} -> {r.status_code}: {r.text[:300]}", r.status_code, errors)
            return r.json() if r.content else {}
        raise RobloxBusy(f"{method} {url} kept failing (rate limited or server errors)")

    def _solve_two_step(self, headers):
        """Answer a 2-step challenge; returns the headers to retry the blocked request with."""
        outer = headers.get("rblx-challenge-id")
        try:
            meta = json.loads(base64.b64decode(headers.get("rblx-challenge-metadata", "")))
            inner, action = meta["challengeId"], meta["actionType"]
        except (ValueError, KeyError, TypeError):
            raise VerificationRequired("Roblox sent a 2-step challenge RoliTrade couldn't read.")
        uid = meta.get("userId") or self.user_id
        with _TWO_STEP_LOCKS.setdefault(str(uid), threading.RLock()):
            return self._answer_two_step(uid, outer, inner, action)

    def _answer_two_step(self, uid, outer, inner, action):
        base = f"https://twostepverification.roblox.com/v1/users/{uid}"
        try:
            conf = self._request("GET", f"{base}/configuration")
            enabled = {_media(m.get("mediaType")) for m in conf.get("methods") or [] if m.get("enabled")}
            media = "authenticator" if "authenticator" in enabled else _media(conf.get("primaryMediaType"))
            if media is None:
                raise VerificationRequired(
                    "Roblox wants 2-step verification by a method RoliTrade can't answer (security key, passkey or "
                    "device approval). Set up an authenticator app on the account, then add its secret on the Accounts page.")
            if media in ("email", "sms"):
                self._request("POST", f"{base}/challenges/{media}/send-code", json={"challengeId": inner, "actionType": action})
            code = self.code_source(media)
            if not code:
                raise VerificationRequired("Roblox asked for a 2-step code and none was given.")
            def verify(code):
                try:
                    return self._request("POST", f"{base}/challenges/{media}/verify",
                                         json={"challengeId": inner, "actionType": action, "code": code})["verificationToken"]
                except RobloxError as e:
                    if e.status != 400:
                        raise
                    raise CodeRejected("Roblox didn't accept the 2-step code.", media) from e
            try:
                token = verify(code)
            except CodeRejected:
                again = self.code_source(media) if media == "authenticator" else None
                if not again:
                    raise
                token = verify(again)  # one more try with the next 30-second code
            done = {"verificationToken": token, "rememberDevice": False, "challengeId": inner, "actionType": action}
            self._request("POST", "https://apis.roblox.com/challenge/v1/continue",
                          json={"challengeId": outer, "challengeType": "twostepverification",
                                "challengeMetadata": json.dumps(done)})
        except VerificationRequired:
            raise
        except (RobloxError, KeyError) as e:
            raise VerificationRequired(f"2-step verification failed (wrong or expired code?): {e}")
        return {"rblx-challenge-id": outer, "rblx-challenge-type": "twostepverification",
                "rblx-challenge-metadata": base64.b64encode(json.dumps(done).encode()).decode()}

    def login(self):
        me = self._request("GET", "https://users.roblox.com/v1/users/authenticated")
        self.user_id, self.name = me["id"], me["name"]
        return me

    def can_trade(self):
        """{'canTrade', 'tradeEligibility', 'freeTradesAllowance', ...}"""
        return self._request("GET", "https://trades.roblox.com/v2/users/me/can-trade")

    def can_trade_with(self, user_id):
        return self._request("GET", f"https://trades.roblox.com/v2/users/{user_id}/can-trade-with")["canTrade"]

    def tradable_items(self, user_id):
        """Every tradable copy a user owns: [{ciid, asset_id, name, serial, on_hold}].
        Roblox rejects page sizes above 25 on this endpoint."""
        out, cursor = [], ""
        while True:
            params = {"limit": 25, "sortBy": "CreationTime"}
            if cursor:
                params["cursor"] = cursor
            page = self._request("GET", f"https://trades.roblox.com/v2/users/{user_id}/tradableItems", params=params)
            for item in page.get("items", []):
                for inst in item.get("instances") or []:
                    out.append(_instance(inst, item))
            cursor = page.get("nextPageCursor")
            if not cursor:
                return out

    def _trade_body(self, their_user_id, give_ciids, get_ciids, give_robux, get_robux):
        return {
            "senderOffer": {"userId": self.user_id, "robux": give_robux, "collectibleItemInstanceIds": list(give_ciids)},
            "recipientOffer": {"userId": int(their_user_id), "robux": get_robux, "collectibleItemInstanceIds": list(get_ciids)},
        }

    def send_trade(self, their_user_id, give_ciids, get_ciids, give_robux=0, get_robux=0):
        body = self._trade_body(their_user_id, give_ciids, get_ciids, give_robux, get_robux)
        # No 429 retry: on send it usually means the 24h trade cap, which waiting a minute won't fix. No retry after
        # a server error either: Roblox may have made the trade before failing, and a retry would send it twice.
        return self._trade_id(self._request("POST", "https://trades.roblox.com/v2/trades/send", retry_429=False,
                                            retry_5xx=False, json=body))

    @staticmethod
    def _trade_id(answer):
        if not isinstance(answer, dict) or "tradeId" not in answer:
            raise RobloxError(f"Roblox answered a send without a trade id: {str(answer)[:200]}")
        return answer["tradeId"]

    def counter_trade(self, trade_id, their_user_id, give_ciids, get_ciids, give_robux=0, get_robux=0):
        """Replace an inbound trade with our own offer. Counts toward the daily send cap like a send."""
        body = self._trade_body(their_user_id, give_ciids, get_ciids, give_robux, get_robux)
        return self._trade_id(self._request("POST", f"https://trades.roblox.com/v2/trades/{trade_id}/counter",
                                            retry_429=False, retry_5xx=False, json=body))

    def trade_list(self, kind, retry_429=True, pages=1):
        """'inbound' | 'outbound' | 'completed' | 'inactive' trades, newest first, up to `pages` pages of 100:
        [{id, user: {id, name}, created, status}]. retry_429=False raises RateLimited instead of waiting."""
        out, cursor = [], None
        for _ in range(pages):
            page = self._request("GET", f"https://trades.roblox.com/v1/trades/{kind}", retry_429=retry_429,
                                 params={"limit": 100, "sortOrder": "Desc", **({"cursor": cursor} if cursor else {})})
            out += page.get("data", [])
            cursor = page.get("nextPageCursor")
            if not cursor:
                break
        return out

    def trade(self, trade_id, retry_429=True):
        """Trade details split into our side and theirs:
        {id, status, partner_id, partner_name, mine: {items, robux}, theirs: {items, robux}}."""
        d = self._request("GET", f"https://trades.roblox.com/v2/trades/{trade_id}", retry_429=retry_429)
        a, b = d.get("participantAOffer") or {}, d.get("participantBOffer") or {}
        mine, theirs = (a, b) if (a.get("user") or {}).get("id") == self.user_id else (b, a)

        def side(offer):
            return {"items": [_instance(i, {}) for i in offer.get("items") or []], "robux": offer.get("robux") or 0}

        user = theirs.get("user") or {}
        return {"id": d.get("tradeId", trade_id), "status": d.get("status"), "partner_id": str(user.get("id")),
                "partner_name": user.get("name") or user.get("displayName") or str(user.get("id")),
                "mine": side(mine), "theirs": side(theirs)}

    def collectible_info(self, asset_id):
        """(collectible item id, lowest resale price or None) for a limited."""
        d = self._request("GET", f"https://economy.roblox.com/v2/assets/{asset_id}/details")
        return d.get("CollectibleItemId"), (d.get("CollectiblesItemDetails") or {}).get("CollectibleLowestResalePrice")

    def sale_history(self, collectible_item_id):
        """[(unix time, average sale price that day, number of sales that day)], newest first, for days with sales."""
        d = self._request("GET", f"https://apis.roblox.com/marketplace-sales/v1/item/{collectible_item_id}/resale-data")
        volume = {p.get("date"): p.get("value") or 0 for p in d.get("volumeDataPoints") or []}
        out = []
        for p in d.get("priceDataPoints") or []:
            try:
                ts = datetime.fromisoformat(p["date"].replace("Z", "+00:00")).timestamp()
            except (KeyError, ValueError, AttributeError):
                continue
            if isinstance(p.get("value"), (int, float)):
                out.append((ts, p["value"], volume.get(p["date"], 1)))
        return sorted(out, reverse=True)

    def accept_trade(self, trade_id):
        """Accept an inbound trade."""
        self._request("POST", f"https://trades.roblox.com/v1/trades/{trade_id}/accept", retry_429=False, retry_5xx=False)

    def decline_trade(self, trade_id):
        """Decline an inbound or cancel one of our outbounds."""
        self._request("POST", f"https://trades.roblox.com/v1/trades/{trade_id}/decline")

    def asset_types(self, asset_ids):
        """{asset_id: assetTypeId}. Catalog details takes 120 per request but omits many old limiteds
        (e.g. limited faces); those fall back to economy asset details, one request each."""
        ids, out = [int(a) for a in asset_ids], {}
        for i in range(0, len(ids), 120):
            body = {"items": [{"itemType": "Asset", "id": a} for a in ids[i:i + 120]]}
            page = self._request("POST", "https://catalog.roblox.com/v1/catalog/items/details", json=body)
            for d in page.get("data", []):
                if d.get("assetType") is not None:
                    out[str(d["id"])] = d["assetType"]
        for a in ids:
            if str(a) not in out:
                try:
                    t = self._request("GET", f"https://economy.roblox.com/v2/assets/{a}/details").get("AssetTypeId")
                except RobloxBusy:  # an outage: waited out once by the caller, not once per item
                    raise
                except RobloxError:
                    continue
                if t is not None:
                    out[str(a)] = t
        return out
