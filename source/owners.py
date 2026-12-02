"""Who owns the items the bot may ask for: each item's owner list (newest copies first), read by the RoliTrade
server and cached in data/owner_cache.json. Picking traders by what they already hold means nearly everyone
checked has a trade that fits, instead of reading the inventories of random owners of one item."""
import os
import threading
import time

import requests

from config import DATA_DIR, load_json, save_json

CACHE_PATH = os.path.join(DATA_DIR, "owner_cache.json")
DROP_SECONDS = 7 * 86400     # lists of items not asked for in this long are dropped from the cache


class OwnerIndex:
    def __init__(self, log):
        self.log = log
        self._lock = threading.Lock()
        # {asset id: {"at": when the server read it, "owners": [user id], "held": [when each got it, 0 = unknown]}}
        self._lists = load_json(CACHE_PATH, {})

    def sync(self, cloud, asset_ids):
        """Fetch the server's lists of these items that are newer than the cached ones, and save the cache.
        Items the server hasn't read yet are queued there and arrive in a later cycle. If the server can't
        be reached, the cached lists are used."""
        with self._lock:
            known = {a: self._lists.get(a, {}).get("at", 0) for a in asset_ids}
        try:
            lists = cloud.owner_lists(known)
        except requests.RequestException as e:
            self.log.warning(f"Couldn't reach the RoliTrade server for owner lists ({e.__class__.__name__}); "
                             f"using the saved ones.")
            return
        if not lists:
            return  # nothing new: the cache file (tens of MB) isn't rewritten
        with self._lock:
            now = time.time()
            for entry in lists.values():
                if isinstance(entry, dict):
                    entry["got"] = now  # kept by when this PC fetched it: the server's own read may be older
            self._lists.update({a: e for a, e in lists.items() if isinstance(e, dict)})
        self.save()

    def holders(self, asset_ids):
        """{user id: {asset id: when they got it (unix time, 0 = unknown)}} for these items, from the cached lists.
        (Lists saved before the server sent hold times have 0 for everyone.)"""
        out = {}
        with self._lock:
            for aid in asset_ids:
                entry = self._lists.get(aid, {})
                held = entry.get("held") or ()
                for i, uid in enumerate(entry.get("owners", ())):
                    out.setdefault(uid, {})[aid] = held[i] if i < len(held) else 0
        return out

    def save(self):
        with self._lock:
            now = time.time()
            self._lists = {a: e for a, e in self._lists.items() if now - (e.get("got") or e.get("at", 0)) < DROP_SECONDS}
            save_json(CACHE_PATH, self._lists)
