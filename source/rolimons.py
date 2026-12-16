"""Rolimons public API: item values, player info, recent trade ads; and an item's list of sales, from its
item sales page. Data from rolimons.com.
Your custom values (data/custom_values.json) replace Rolimons' value for the items you set them on."""
import json
import os
import threading
import time
from dataclasses import dataclass, replace

import requests

from config import DATA_DIR, load_json, save_json

ITEMS_URL = "https://api.rolimons.com/items/v2/itemdetails"
PLAYER_URL = "https://api.rolimons.com/players/v1/playerinfo/{}"
ADS_URL = "https://api.rolimons.com/tradeads/v1/getrecentads"
ITEM_SALES_URL = "https://www.rolimons.com/itemsales/{}"
PLAYER_CACHE_PATH = os.path.join(DATA_DIR, "playerinfo_cache.json")
CUSTOM_VALUES_PATH = os.path.join(DATA_DIR, "custom_values.json")
PLAYER_CACHE_SECONDS = 3600  # last-online / RAP filters use this, so keep it reasonably fresh
CREATE_AD_URL = "https://api.rolimons.com/tradeads/v1/createad"
ITEMS_REFRESH_SECONDS = 120  # Rolimons asks for at most one itemdetails fetch every minute or two
# what a trade ad asks for, as Rolimons numbers its request tags
AD_TAG = {1: "demand", 2: "rares", 3: "robux", 4: "any", 5: "upgrade", 6: "downgrade", 7: "rap", 8: "wishlist",
          9: "projecteds", 10: "adds"}


class Busy(Exception):
    """Rolimons' player lookup limit is used up until .until (unix time)."""

    def __init__(self, until):
        super().__init__(f"Rolimons lookup limit reached until {time.strftime('%H:%M:%S', time.localtime(until))}")
        self.until = until


@dataclass
class Item:
    asset_id: str
    name: str
    rap: int
    value: int        # Rolimons value, or -1 if the item is RAP-only (unvalued)
    demand: int       # -1 none, 0 terrible .. 4 amazing
    trend: int        # -1 none, 0 lowering, 1 unstable, 2 stable, 3 raising, 4 fluctuating
    projected: bool
    rare: bool
    custom: bool = False  # value is one you set, not Rolimons'
    acronym: str = ""     # Rolimons' short name, e.g. "BIH"
    hyped: bool = False   # Rolimons marks its demand as hype-driven, so its value may swing

    @property
    def valued(self):
        return self.value > 0

    @property
    def worth(self):
        """What the bot counts the item as: its value if valued, else its RAP."""
        return self.value if self.valued else self.rap


class Rolimons:
    def __init__(self):
        self.s = requests.Session()
        self._raw, self._items_at = {}, 0.0  # as Rolimons lists them
        self._fetched_at = 0.0               # when Rolimons last answered with item data
        self._items = None                   # _raw with your custom values applied; None = rebuild
        self._lock = threading.Lock()
        self._player_gate = threading.Lock()  # held across a player lookup (its 1-second spacing and the request)
        self._last_player_call = 0.0
        self._busy_until = 0.0   # Rolimons said 429: no player lookups until then
        self._players = load_json(PLAYER_CACHE_PATH, {})
        self._custom = load_json(CUSTOM_VALUES_PATH, {})  # {asset_id: your value}

    def age(self):
        """Seconds since Rolimons last answered with item values (they're kept and reused while it's unreachable)."""
        with self._lock:
            return time.time() - self._fetched_at

    def items(self):
        """{asset_id: Item} with your custom values applied, refreshed at most every 2 minutes. The same dict
        comes back until Rolimons data or a custom value changes."""
        with self._lock:
            if time.time() - self._items_at > ITEMS_REFRESH_SECONDS or not self._raw:
                try:
                    r = self.s.get(ITEMS_URL, timeout=30)
                    r.raise_for_status()
                    raw = r.json()["items"]
                    if not isinstance(raw, dict) or not raw:
                        raise ValueError("no items")
                except (requests.RequestException, ValueError, KeyError, TypeError) as e:
                    if not self._raw:
                        if isinstance(e, requests.RequestException):
                            raise
                        raise requests.ConnectionError("Rolimons sent no item data") from e
                    self._items_at = time.time() - ITEMS_REFRESH_SECONDS + 30  # keep the last values, retry in 30s
                else:
                    # [name, acronym, rap, value, default_value, demand, trend, projected, hyped, rare, ...]
                    self._raw = {
                        aid: Item(aid, v[0], v[2], v[3], v[5], v[6], v[7] == 1, v[9] == 1, acronym=v[1] or "", hyped=v[8] == 1)
                        for aid, v in raw.items()
                    }
                    self._items_at = self._fetched_at = time.time()
                    self._items = None
            if self._items is None:
                self._items = dict(self._raw)
                for aid, value in self._custom.items():
                    if aid in self._raw:
                        self._items[aid] = replace(self._raw[aid], value=value, custom=True)
            return self._items

    def listed(self, asset_id):
        """The item exactly as Rolimons lists it (ignoring your custom value), or None."""
        self.items()
        return self._raw.get(str(asset_id))

    def custom_values(self):
        """{asset_id: your value}"""
        with self._lock:
            return dict(self._custom)

    def set_custom_value(self, asset_id, value):
        """Count the item as worth value (an int > 0), or None to go back to Rolimons' value."""
        with self._lock:
            if value is None:
                self._custom.pop(str(asset_id), None)
            else:
                self._custom[str(asset_id)] = value
            save_json(CUSTOM_VALUES_PATH, self._custom)
            self._items = None

    def player(self, user_id):
        """Rolimons player info (value, rap, premium, last_online, rolibadges...), cached. None if Rolimons has
        no data. Raises Busy while Rolimons' lookup limit (about 900 per window) is used up."""
        uid = str(user_id)

        def cached():
            with self._lock:
                hit = self._players.get(uid)
                if hit and time.time() - hit["_at"] < PLAYER_CACHE_SECONDS:
                    return hit
                if time.time() < self._busy_until:
                    raise Busy(self._busy_until)

        hit = cached()
        if hit:
            return hit
        # one lookup a second, queued on a lock of their own: item values and the Settings page never wait behind it
        with self._player_gate:
            hit = cached()  # another thread may have looked them up while this one queued
            if hit:
                return hit
            wait = 1.0 - (time.time() - self._last_player_call)
            if wait > 0:
                time.sleep(wait)
            self._last_player_call = time.time()
            r = self.s.get(PLAYER_URL.format(uid), timeout=20)
            if r.status_code == 429:
                try:
                    retry = float(r.headers.get("Retry-After") or 60)
                except ValueError:
                    retry = 60
                with self._lock:
                    self._busy_until = time.time() + retry + 1
                raise Busy(self._busy_until)
            if r.status_code >= 500:
                r.raise_for_status()  # Rolimons is down: a network error to wait out, not "no such player"
            if not r.ok:
                return None
            info = r.json()
            if not isinstance(info, dict) or not info.get("success"):
                return None
            info["_at"] = time.time()
            with self._lock:
                self._players[uid] = info
            return info

    def item_sales(self, asset_id):
        """An item's recent sales, oldest first, as its Rolimons item sales page lists them:
        [(unix time, sale price, RAP before that sale)]. Raises requests.RequestException, or ValueError / KeyError /
        TypeError if the page doesn't hold the list."""
        r = self.s.get(ITEM_SALES_URL.format(asset_id), timeout=30)
        r.raise_for_status()
        d = json.JSONDecoder().raw_decode(r.text, r.text.index("{", r.text.index("var item_sales")))[0]
        return list(zip(d["timestamp_list"], d["sale_price_list"], d["sale_rap_list"]))

    def save_cache(self):
        with self._lock:
            # entries past PLAYER_CACHE_SECONDS are never used again (player() refetches them), so drop them
            cutoff = time.time() - PLAYER_CACHE_SECONDS
            self._players = {u: info for u, info in self._players.items() if info.get("_at", 0) >= cutoff}
            save_json(PLAYER_CACHE_PATH, self._players)

    def post_trade_ad(self, roli_verification, player_id, offer_ids, request_ids, tags):
        """Post a trade ad as this player. 'posted', 'cooldown' (Rolimons' 15-minute wait isn't over),
        'expired' (the _RoliVerification is invalid or expired), 'busy' (too many requests) or 'failed: ...'."""
        body = {"player_id": int(player_id), "offer_item_ids": [int(a) for a in offer_ids],
                "request_item_ids": [int(a) for a in request_ids], "request_tags": list(tags)}
        try:
            r = requests.post(CREATE_AD_URL, json=body, timeout=20,
                              headers={"Cookie": f"_RoliVerification={roli_verification}"})
        except requests.RequestException as e:
            return f"failed: {e.__class__.__name__}"
        return {201: "posted", 400: "cooldown", 401: "expired", 422: "expired", 429: "busy"}.get(r.status_code,
                                                                                f"failed: HTTP {r.status_code}")

    def recent_ads(self):
        """{user id: {"at", "offer": asset ids they put up, "request": asset ids they ask for, "tags": request tags
        (AD_TAG names)}} for the trade ads posted on Rolimons in the last few minutes, each poster's newest ad.
        {} if Rolimons can't be read."""
        try:
            r = self.s.get(ADS_URL, timeout=20)
            ads = r.json().get("trade_ads", []) if r.ok else []
        except (requests.RequestException, ValueError):
            return {}
        out = {}
        for ad in ads:
            try:
                uid, at, offer, request = str(ad[2]), float(ad[1]), ad[4], ad[5]
                found = {"at": at, "offer": {str(a) for a in offer.get("items", [])},
                         "request": {str(a) for a in request.get("items", [])},
                         "tags": {AD_TAG[t] for t in request.get("tags", []) if t in AD_TAG}}
            except (IndexError, TypeError, ValueError, AttributeError):
                continue  # an ad in a shape we don't know: skip it
            if uid not in out or at > out[uid]["at"]:
                out[uid] = found
        return out
