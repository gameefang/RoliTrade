"""Sales-history checks on an item, from Roblox's own resale data:

- projected: its RAP is propped up above what it really sells for now. Rolimons flags it, or its last
  few days of sales are well under RAP, or its cheapest listing is well under RAP while recent sales
  are under RAP too. Or it's RAP-only and its price jumped in the last two days (a "silent" projected
  that Rolimons hasn't flagged yet). Never asked for, and never counted toward a good inbound.
- possibly inflated: a one-off sale in the last week far above its other recent sales (which pushes
  RAP up). Not asked for; a good inbound with one still alerts, with a note.
- slow seller: fewer sales per day than your minimum. Not asked for.
- slower than your item: with 'match daily sales to your items' on, an item that sells less often
  than the slowest item you give in that trade. Not asked for (checked in bot._pick_clean).
- rising: a valued item whose RAP is at or near its value while most of its recent sales went for more
  than its value, so its value is likely to be raised. Yours are kept ('hold rising items'), and in
  downgrades theirs are asked for first ('ask for rising items first').

A small part of a trade (bot._pick_clean decides) is judged leniently: neither sales-rate check applies,
and its cheapest listing is held to 'small item min best price to rap ratio' instead of the usual ratio.

"Recent" means the last few days that had sales, not a fixed calendar window, so a rising item is
judged by what it sells for now rather than a month-old average.
"""
import statistics
import threading
import time
from dataclasses import dataclass

from roblox_api import RobloxBusy, RobloxError, VerificationRequired

DAY = 86400
CACHE_SECONDS = 3 * 3600     # sales data is daily, so a few hours old is fine
RECENT_SALE_DAYS = 5         # an item's current price = median of its last this-many days with sales
STALE_DAYS = 90              # ... ignoring sales older than this
MIN_RECENT = 3               # fewer recent sale days than this = too little data to call it projected
RATE_DAYS = 30               # window for the daily sales rate
SPIKE_DAYS = 7               # a high sale within this many days counts as recent
SPIKE_RATIO = 1.5            # ... and is irregular at this many times the other recent sale days
SPIKE_MAX_VOLUME = 2         # ... on a day with this few sales (real demand moves on many sales)
SPIKE_BASELINE = 10          # the other recent sale days compared against
SURGE_DAYS = 2               # a RAP-only item's price over these days, against the sale days before them
RISING_DAYS = 30             # sales older than this say nothing about an item rising now


@dataclass
class Verdict:
    projected: str = None    # why it looks projected
    inflated: str = None     # note about an irregular recent sale
    slow: str = None         # why it sells too rarely

    @property
    def bad(self):
        """Not something to ask for."""
        return bool(self.projected or self.inflated or self.slow)

    @property
    def reason(self):
        return self.slow or self.projected or self.inflated


class SalesChecker:
    def __init__(self, log):
        self.log = log
        self._lock = threading.Lock()
        self._data = {}      # asset id -> (fetched at, (lowest listing, [(ts, price, volume)]) or None)
        self._failed = set()  # asset ids whose last sales lookup failed (their verdict is a guess)

    def check(self, client, item, rules, small=False):
        """Verdict for one Rolimons Item, looking its sales up if needed. Unknown (lookup failed) counts as clean.
        small: the item is a small part of the trade, so it's judged leniently."""
        if item.projected:
            return Verdict(projected="Rolimons marks it projected")
        return self._judge(item, rules, self._sales(client, item.asset_id), small)

    def unknown(self, item):
        """Whether this item's last sales lookup failed, so check() could only call it clean by default."""
        with self._lock:
            return item.asset_id in self._failed

    def cached(self, item, rules, small=False):
        """Verdict from sales already loaded (never makes a request), or None if this item's sales aren't loaded."""
        if item.projected:
            return Verdict(projected="Rolimons marks it projected")
        with self._lock:
            hit = self._data.get(item.asset_id)
        if not hit or time.time() - hit[0] >= CACHE_SECONDS:
            return None
        return self._judge(item, rules, hit[1], small)

    def _judge(self, item, rules, data, small=False):
        if data is None or item.rap <= 0:
            return Verdict()
        best, points = data
        now = time.time()
        v = Verdict()

        rate = self._rate(points)
        if not small and rules.min_daily_sales and rate < rules.min_daily_sales:
            v.slow = f"sells {rate:.2f}/day over the last {RATE_DAYS} days, under your {rules.min_daily_sales:g}/day"

        recent = [p for ts, p, _ in points[:RECENT_SALE_DAYS] if now - ts <= STALE_DAYS * DAY]
        if len(recent) >= MIN_RECENT:
            current = statistics.median(recent)
            best_ratio = rules.small_best_price_ratio if small else rules.min_best_price_ratio
            if rules.min_recent_sale_ratio and current < rules.min_recent_sale_ratio * item.rap:
                v.projected = (f"its last {len(recent)} sale days were ~{current:,.0f}, "
                               f"under {rules.min_recent_sale_ratio:.0%} of its RAP {item.rap:,}")
            elif best and best_ratio and best < best_ratio * item.rap and current < item.rap:
                v.projected = (f"cheapest listing {best:,} is under {best_ratio:.0%} of its RAP "
                               f"{item.rap:,} and recent sales (~{current:,.0f}) are under RAP too")

        # a RAP-only item whose price jumped in the last couple of days: RAP trails its sales, so the checks
        # above (RAP propped up over sales) only catch it once the climb is over
        if not v.projected and rules.max_recent_rise and not item.valued:
            latest = [p for ts, p, _ in points if now - ts <= SURGE_DAYS * DAY]
            before = [p for ts, p, _ in points if SURGE_DAYS * DAY < now - ts <= STALE_DAYS * DAY][:SPIKE_BASELINE]
            if latest and len(before) >= MIN_RECENT:
                price, usual = statistics.median(latest), statistics.median(before)
                if usual > 0 and price >= (1 + rules.max_recent_rise) * usual:
                    v.projected = (f"its price rose {price / usual - 1:.0%} in the last {SURGE_DAYS} days "
                                   f"(~{price:,.0f}, was ~{usual:,.0f})")

        spikes = [(ts, p) for ts, p, n in points if now - ts <= SPIKE_DAYS * DAY and n <= SPIKE_MAX_VOLUME]
        if spikes:
            ts, p = max(spikes, key=lambda x: x[1])
            base = [(q, n) for t, q, n in points[:SPIKE_BASELINE + 1] if t != ts and now - t <= STALE_DAYS * DAY]
            others = [q for q, _ in base]
            # other days selling near that price, on more sales than a one-off: the price really moved there
            backed = sum(n for q, n in base if q * SPIKE_RATIO > p) > SPIKE_MAX_VOLUME
            if len(others) >= MIN_RECENT and not backed:
                usual = statistics.median(others)
                if usual > 0 and p >= SPIKE_RATIO * usual:
                    v.inflated = (f"possibly inflated: sold for {p:,} on {time.strftime('%b %d', time.gmtime(ts))}, "
                                  f"its other recent sales ~{usual:,.0f} (RAP {item.rap:,})")
        return v

    def rising(self, client, item, rules):
        """Why this item looks set to rise in value, or None (also when its sales can't be read). RAP above
        value is enough by itself. Otherwise its sales are looked up if needed, but only for an item Rolimons'
        numbers allow (rules.could_rise), so most cost nothing.
        A sale is positive when it went for more than the RAP before it (it pushed RAP up, as a price on the
        climb does) or for more than the item's value. Roblox gives a day's sales at that day's average price,
        so a day's sales are judged together, against the RAP going into that day."""
        if not rules.could_rise(item):
            return None
        if item.rap > item.value:
            return f"RAP {item.rap:,} is above its value {item.value:,}"
        data = self._sales(client, item.asset_id)
        if data is None:
            return None
        rap, before = None, {}
        for ts, p, n in reversed(data[1]):  # oldest first: every sale moves RAP a tenth of the way to its price
            before[ts] = rap = p if rap is None else rap
            rap = p + (rap - p) * 0.9 ** max(1, n)
        now = time.time()
        recent = [(p, max(1, n), before[ts]) for ts, p, n in data[1][:RECENT_SALE_DAYS] if now - ts <= RISING_DAYS * DAY]
        sold, positive = sum(n for _, n, _ in recent), sum(n for p, n, was in recent if p > was or p > item.value)
        if len(recent) < MIN_RECENT or positive < rules.rising_share * sold:
            return None
        return (f"RAP {item.rap:,} against value {item.value:,}, and {positive} of its last {sold} sales pushed its RAP up "
                f"or went for more than its value")

    def market(self, client, item):
        """An item's recent market, looking its sales up if needed: {"recent": median price of its last few sale
        days, "earlier": median of the sale days before those, "rate": sales per day, "best": cheapest listing}.
        Any of them may be None; {} if Roblox has no data or the lookup failed."""
        data = self._sales(client, item.asset_id)
        if data is None:
            return {}
        best, points = data
        prices = [p for ts, p, _ in points if time.time() - ts <= STALE_DAYS * DAY]
        recent, earlier = prices[:RECENT_SALE_DAYS], prices[RECENT_SALE_DAYS:RECENT_SALE_DAYS + 15]
        return {"recent": statistics.median(recent) if len(recent) >= MIN_RECENT else None,
                "earlier": statistics.median(earlier) if len(earlier) >= MIN_RECENT else None,
                "rate": self._rate(points), "best": best}

    def daily_rate(self, client, item):
        """Sales per day over the last RATE_DAYS days, looking them up if needed. None if unknown."""
        data = self._sales(client, item.asset_id)
        return None if data is None else self._rate(data[1])

    def cached_rate(self, item):
        """daily_rate from sales already loaded (never makes a request), or None if they aren't loaded."""
        with self._lock:
            hit = self._data.get(item.asset_id)
        if not hit or time.time() - hit[0] >= CACHE_SECONDS or hit[1] is None:
            return None
        return self._rate(hit[1][1])

    @staticmethod
    def _rate(points):
        now = time.time()
        return sum(n for ts, _, n in points if now - ts <= RATE_DAYS * DAY) / RATE_DAYS

    def _sales(self, client, asset_id):
        """(lowest listing, [(ts, price, volume)] newest first) or None if Roblox has no data / the lookup failed."""
        with self._lock:
            hit = self._data.get(asset_id)
        if hit and time.time() - hit[0] < CACHE_SECONDS:
            return hit[1]
        try:
            cid, best = client.collectible_info(asset_id)  # the lowest listing changes, so re-read it each refresh
            result = (best, client.sale_history(cid)) if cid else None
        except (RobloxBusy, VerificationRequired):
            raise  # an outage or a 2-step check: for the caller to wait out, not a reason to call the item clean
        except RobloxError as e:
            self.log.warning(f"Couldn't load sales for item {asset_id} (treated as clean): {e}")
            with self._lock:
                self._failed.add(asset_id)
            return None
        with self._lock:
            self._data[asset_id] = (time.time(), result)
            self._failed.discard(asset_id)
        return result
