"""RoUtility (routility.io) trade ads: posting and deleting this account's ads through its RoUtility sign-in.

RoUtility signs you in with Roblox; RoliTrade keeps the cookies of that sign-in (encrypted, accounts.py) and
sends them only to routility.io, the same way the site itself does: a CSRF token from /api/auth/csrf goes along
with every change. RoUtility allows 60 ads a day and its ads stay up until deleted, so the bot deletes the ad it
posted last before posting the next one (never ads you posted yourself).
"""
import re

import requests

BASE = "https://routility.io"
USER_AGENT = "RoliTrade (+https://github.com/gameefang/RoliTrade)"
DAILY_CAP = 55           # RoUtility allows 60 ads a day; the bot leaves a few for you
MAX_SIDE = 4             # RoUtility's slots per side
TAGS = ("any", "demand", "rares", "robux", "upgrade", "downgrade", "rap", "wishlist", "projecteds", "adds")


class RoUtility:
    def __init__(self, cookies):
        """cookies: the routility.io cookies of a signed-in browser, as a Cookie header ('a=1; b=2')."""
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": USER_AGENT, "Cookie": cookies, "Accept": "application/json"})

    def me(self):
        """(roblox user id, name) of who these cookies are signed in as, or None if they aren't (or the site can't
        be reached)."""
        try:
            r = self.s.get(BASE + "/api/auth/me", timeout=20)
            info = r.json() if r.ok else None
        except (requests.RequestException, ValueError):
            return None
        if not isinstance(info, dict):
            return None
        roblox = info.get("roblox") if isinstance(info.get("roblox"), dict) else {}
        uid = info.get("roblox_id") or roblox.get("roblox_id")
        name = info.get("roblox_username") or roblox.get("username") or info.get("username") or ""
        return (str(uid), str(name)) if uid else None

    def _csrf(self):
        r = self.s.get(BASE + "/api/auth/csrf", timeout=20)
        if r.status_code in (401, 403):
            return None
        r.raise_for_status()  # a 429 or a server error is the site being busy, not an expired sign-in
        token = r.json().get("csrf")
        return token if isinstance(token, str) and token else None

    def mine(self):
        """{"ads": [...], "posted_24h", "daily_limit", "next_post_at"} for this sign-in, or None."""
        try:
            r = self.s.get(BASE + "/api/ads/mine", timeout=20)
            return r.json() if r.ok else None
        except (requests.RequestException, ValueError):
            return None

    def post_ad(self, offer_ids, request_ids, tags):
        """Post a trade ad. ('posted', ad id or None), ('cooldown', seconds left), ('expired', None) when the sign-in
        is no longer valid, ('busy', None) when rate limited, or ('failed: ...', None)."""
        body = {"offering": [{"asset_id": str(a)} for a in offer_ids][:MAX_SIDE],
                "looking_for": ([{"asset_id": str(a)} for a in request_ids]
                                + [{"type": "tag", "tag": t} for t in tags])[:MAX_SIDE],
                "note": "", "show_as": "roblox"}
        try:
            token = self._csrf()
            if token is None:
                return "expired", None
            r = self.s.post(BASE + "/api/ads/", json=body, headers={"X-CSRF-Token": token}, timeout=20)
        except (requests.RequestException, ValueError) as e:
            if getattr(getattr(e, "response", None), "status_code", None) == 429:
                return "busy", None
            return f"failed: {e.__class__.__name__}", None
        try:
            answer = r.json()
        except ValueError:
            answer = {}
        if r.ok:
            ad = answer.get("ad") if isinstance(answer.get("ad"), dict) else answer
            return "posted", (ad.get("id") if isinstance(ad, dict) else None)
        error = str(answer.get("error") or f"HTTP {r.status_code}")[:200]
        wait = re.search(r"Wait (?:(\d+)h )?(\d+)m(?: (\d+)s)?", error)
        if wait:
            h, m, s = (int(x or 0) for x in wait.groups())
            return "cooldown", h * 3600 + m * 60 + s
        if r.status_code == 401:
            return "expired", None
        if r.status_code == 429:
            return "busy", None
        return f"failed: {error}", None

    def delete_ad(self, ad_id):
        """Take down one of this sign-in's ads. True if it's gone (or was already)."""
        try:
            token = self._csrf()
            if token is None:
                return False
            r = self.s.delete(f"{BASE}/api/ads/{ad_id}", headers={"X-CSRF-Token": token}, timeout=20)
        except (requests.RequestException, ValueError):
            return False
        return r.ok or r.status_code == 404
