"""Trade generation: which items may be offered or asked for, the trade to send (or counter) one
user, and how good an existing trade is.

Worth of an item = Rolimons value if valued, else RAP. Gain % = (their worth - your worth) / your worth.
Shape: you give more items than you get = upgrade, fewer = downgrade; equal counts are an upgrade
when their biggest item is worth more than your biggest, else a downgrade.
"""
import bisect
import itertools
import math
import random
import time
from collections import Counter
from dataclasses import dataclass

FACE, GEAR = 18, 19
MAX_SIDE = 4              # Roblox's per-side item limit
MAX_OFFER_ITEMS = 30      # offer combos grow as n^4, so bigger inventories are sampled per cycle
MAX_REQUEST_ITEMS = 16    # their most valuable eligible items considered
MAX_PER_BAND = 40         # offer combos checked per (their combo, give size, shape)
USER_TIME_LIMIT = 5.0     # seconds spent searching one user's inventory

T, FG, FI = "Trading", "Item types", "What to ask for"
GO, FU, TI = "Item & trader minimums", "Who to trade with", "RAP sum tiers"
DN, TV = "Discord alerts", "Variety"
IS, NT, PD, OS = "Auto-counter", "Good inbound bands", "Projected items", "Outbound canceller"


@dataclass
class Side:
    pairs: tuple          # ((instance, Item), ...)
    worth: int
    rap: int
    top: int              # worth of the biggest item
    valued_worth: int
    asset_ids: tuple

    @classmethod
    def of(cls, pairs):
        return cls(tuple(pairs), sum(i.worth for _, i in pairs), sum(i.rap for _, i in pairs),
                   max(i.worth for _, i in pairs), sum(i.worth for _, i in pairs if i.valued),
                   tuple(sorted(i.asset_id for _, i in pairs)))


@dataclass
class Trade:
    give: Side
    get: Side
    kind: str             # "upgrade" | "downgrade"
    gain_pct: float
    score: float          # 0..1, where gain_pct sits inside its band (0 = bottom, 1 = top)
    via: str = ""         # "ad" when the trade was shaped by the trader's own trade ad


class Rules:
    """All RoliTrade settings, read and validated once per cycle."""

    def __init__(self, st):
        if getattr(st, "broken", None):
            raise ValueError(f"config.cfg can't be read ({st.broken}). Fix the file, or open Settings and press Save "
                             f"to start again from the defaults (the unreadable file is kept as config.cfg.bad)")
        mode = st.text(T, "trade mode").lower()
        if mode not in ("both", "upgrade", "downgrade"):
            raise ValueError(f"[{T}] trade mode must be both, upgrade or downgrade, got {mode!r}")
        def counts(prefix):
            def c(key):
                return max(1, min(MAX_SIDE, st.int(T, prefix + key)))
            return (range(c("minimum items on your side"), c("maximum items on your side") + 1),
                    range(c("minimum items on their side"), c("maximum items on their side") + 1))

        self.mode = mode
        self.kinds = ("upgrade", "downgrade") if mode == "both" else (mode,)
        # item counts per shape: an upgrade always fits the 'upgrade ...' counts and a downgrade the
        # 'downgrade ...' counts; in 'both' mode the plain counts limit both on top of that
        overall = counts("")
        self.shapes = {}
        for kind in self.kinds:
            give, get = counts(kind + " ")
            if mode == "both":
                give = range(max(give.start, overall[0].start), min(give.stop, overall[0].stop))
                get = range(max(get.start, overall[1].start), min(get.stop, overall[1].stop))
            if not give or not get:
                raise ValueError(f"[{T}] the {kind} item counts leave no allowed trade size "
                                 f"(a minimum is above its maximum, or outside the plain item counts)")
            self.shapes[kind] = (give, get)
        self.give_sizes = sorted({n for give, _ in self.shapes.values() for n in give})
        self.get_sizes = sorted({n for _, get in self.shapes.values() for n in get})

        self.bands = {
            "upgrade": self._band(st.float(T, "min upgrade score percentage"), st.float(T, "max upgrade score percentage"), "upgrade"),
            "downgrade": self._band(st.float(T, "min downgrade score percentage"), st.float(T, "max downgrade score percentage"), "downgrade"),
        }
        self.tiers = []  # [(top rap sum, {kind: band})], ascending
        if st.bool(TI, "enable rap sum tiers"):
            for n in range(1, 7):
                vals = [st.opt_float(TI, f"tier {n} {k}") for k in ("up min", "up max", "dn min", "dn max")]
                if None in vals:
                    continue
                top = st.opt_float(TI, f"tier {n} top")
                self.tiers.append((math.inf if top is None else top, {
                    "upgrade": self._band(vals[0], vals[1], f"tier {n} upgrade"),
                    "downgrade": self._band(vals[2], vals[3], f"tier {n} downgrade"),
                }))
            self.tiers.sort(key=lambda t: t[0])

        # centerpiece: a downgrade's biggest incoming item must be clearly smaller than your biggest item,
        # and an upgrade's biggest outgoing item clearly smaller than theirs
        self.strict_centerpiece = st.bool(T, "enable strict centerpiece")
        self.centerpiece_pct = {"upgrade": st.float(T, "upgrade centerpiece pct"),
                                "downgrade": st.float(T, "downgrade centerpiece pct")}

        self.rap_gain_min = st.opt_float(T, "minimum rap gain")
        self.rap_gain_max = st.opt_float(T, "maximum rap gain")
        self.rap_sum_min = st.opt_float(T, "minimum rap sum of trade")
        self.rap_sum_max = st.opt_float(T, "maximum rap sum of trade")
        self.flat_robux = st.int(T, "flat offer robux")
        self.max_per_run = st.int(T, "max trades per run")
        self.offload_first = st.ids(T, "items to trade away first")
        # your items that only ever go out in one kind of trade, and are tried before your other items
        self.focus = {"downgrade": st.ids(T, "focus on downgrading"), "upgrade": st.ids(T, "focus on upgrading")}
        both = sorted(self.focus["downgrade"] & self.focus["upgrade"])
        if both:
            raise ValueError(f"[{T}] item {both[0][:40]} is on both focus lists; an item can focus on downgrading "
                             f"or on upgrading, not both")
        for kind, ids in self.focus.items():
            if ids and kind not in self.kinds:
                raise ValueError(f"[{T}] focus on {kind[:-1]}ing lists items, but trade mode is {mode}s only, so "
                                 f"they'd never be traded. Set trade mode to both, or empty that list")
        self.focus_ids = self.focus["downgrade"] | self.focus["upgrade"]
        self.give_first = self.offload_first | self.focus_ids
        # your items worth less or more than these are never offered (blank or 0 = no limit)
        self.offer_worth_min = st.opt_float(T, "minimum worth of item to offer") or 0
        self.offer_worth_max = st.opt_float(T, "maximum worth of item to offer") or math.inf
        if self.offer_worth_min > self.offer_worth_max:
            raise ValueError(f"[{T}] minimum worth of item to offer ({self.offer_worth_min:g}) is above the maximum "
                             f"({self.offer_worth_max:g}), so nothing could ever be offered")
        cap = st.opt_float(T, "premium daily trade cap")
        self.daily_cap = 100 if cap is None else int(cap)   # 0 = no cap of our own; Roblox still refuses past its limit
        if self.daily_cap < 0:
            raise ValueError(f"[{T}] premium daily trade cap can't be negative (0 = no cap)")
        self.scanned_expiry_days = st.float(T, "scanned users expiry days")
        self.recontact_accepters = st.bool(T, "recontact accepters")
        self.accepter_recontact_days = st.float(T, "accepter recontact days")
        self.send_delay = st.float(T, "trade send delay seconds")

        self.trade_for_rares = st.bool(FG, "trade for rares")
        self.trade_for_hyped = st.bool(FG, "trade for hyped")
        self.trade_for_faces = st.bool(FG, "trade for faces")
        self.trade_for_gears = st.bool(FG, "trade for gears")

        self.nft = _nft_list(st.raw(FI, "nft"))  # {asset id: copies to keep, None = every copy}
        self.nfr = st.ids(FI, "nfr")
        self.min_demand = st.int(FI, "minimum valued item demand")
        self.min_valued_portion = st.float(FI, "minimum valued portion in request")
        self.max_rap_unvalued = st.opt_float(FI, "maximum rap of unvalued request item")
        self.max_rap_valued = st.opt_float(FI, "maximum rap of valued request item")
        self.include_unvalued = st.bool(FI, "include unvalued request items")
        self.include_valued = st.bool(FI, "include valued request items")
        self.max_value_above_rap_pct = st.opt_float(FI, "max value above rap pct")
        self.max_value_above_rap = st.opt_float(FI, "max value above rap") or 0  # Robux; blank or 0 = off
        self.max_valued_universe = st.int(FI, "maximum valued items in universe")
        self.max_unvalued_universe = st.int(FI, "maximum unvalued items in universe")

        self.min_value_item = st.opt_float(GO, "minimum value of item") or 0
        self.min_rap_item = st.opt_float(GO, "minimum rap of item") or 0
        self.min_trend = st.int(GO, "minimum trend of item")
        self.verified_only = st.text(GO, "verified filter").lower() == "verified"
        self.max_days_offline = st.opt_float(GO, "max days since last online")

        self.min_total_items = st.int(FU, "minimum total items")
        self.max_user_rap = st.opt_float(FU, "maximum user rap")
        self.blocked = st.ids(FU, "blocked user ids")
        self.smart_targeting = st.bool(FU, "smart targeting")  # Accept Radar
        self.max_held_days = st.opt_float(FU, "skip owners holding items for days")
        self.decline_missing = st.bool("Missing items", "decline inbounds missing items")

        RI = "Rising items"  # what counts as rising: could_rise() here, then its sales (sales.py)
        self.hold_rising = st.bool(RI, "hold rising items")
        self.ask_rising = st.bool(RI, "ask for rising items first")
        self.rising_gap = st.opt_float(RI, "rising max rap below value") or 0
        self.rising_share = st.float(RI, "rising min positive sales pct") / 100
        if not 0 < self.rising_share <= 1:
            raise ValueError(f"[{RI}] rising min positive sales pct must be above 0 and at most 100")

        AA = "Auto-accept"
        self.auto_accept = st.bool(AA, "auto accept trades")
        self.accept_bands = {
            "upgrade": (st.float(AA, "accept upgrade min"), _or_inf(st.opt_float(AA, "accept upgrade max"))),
            "downgrade": (st.float(AA, "accept downgrade min"), _or_inf(st.opt_float(AA, "accept downgrade max"))),
        }
        self.max_accepts_per_day = st.int(AA, "max accepts per day")

        AD = "Anti-double trade"  # while on, the bot does nothing but watch for this person's winning inbound
        self.anti_double = st.bool(AD, "anti double trade")
        self.anti_double_user = st.text(AD, "watch username").lstrip("@").lower()
        self.anti_double_min = st.float(AD, "minimum win pct")
        self.anti_double_nft = st.bool(AD, "check nft items")
        if self.anti_double and not self.anti_double_user:
            raise ValueError(f"[{AD}] give the username to watch for, or turn anti-double trade off")

        TA = "Trade ads"
        self.post_ads = st.bool(TA, "post trade ads")                 # on Rolimons
        self.post_routility = st.bool(TA, "post routility ads")
        self.ad_minutes = max(15.0, st.float(TA, "minutes between ads"))
        # a side's list holds item IDs and "auto" entries: each "auto" is a slot the bot fills for every ad
        self.ad_offer_auto, self.ad_request_auto = (
            sum(x.strip().lower() == AD_AUTO for x in st.raw(TA, key).split(","))
            for key in ("ad offer item ids", "ad request item ids"))
        self.ad_offer_ids = {i for i in st.ids(TA, "ad offer item ids") if i.lower() != AD_AUTO}
        self.ad_request_ids = {i for i in st.ids(TA, "ad request item ids") if i.lower() != AD_AUTO}
        for key, ids in (("ad offer item ids", self.ad_offer_ids), ("ad request item ids", self.ad_request_ids)):
            odd = sorted(i for i in ids if not (i.isascii() and i.isdigit()))
            if odd:
                raise ValueError(f"[{TA}] {key} must be item IDs (numbers) or {AD_AUTO}, got {odd[0][:40]!r}")
        self.ad_tags = [t.strip().lower() for t in st.text(TA, "ad request tags").split(",") if t.strip()]
        bad = [t for t in self.ad_tags if t not in AD_TAGS]
        if bad:
            raise ValueError(f"[{TA}] unknown ad request tag {bad[0]!r}; use any of {', '.join(AD_TAGS)}")
        if len(self.ad_offer_ids) + self.ad_offer_auto > 4:
            raise ValueError(f"[{TA}] a trade ad offers at most 4 items")
        if len(self.ad_request_ids) + self.ad_request_auto + len(self.ad_tags) > 4:
            raise ValueError(f"[{TA}] a trade ad asks for at most 4 items and tags together")
        if (self.post_ads or self.post_routility) and not (self.ad_request_ids or self.ad_tags or self.ad_request_auto):
            raise ValueError(f"[{TA}] give the ad at least one item or tag to ask for")
        self.webhook = st.text(DN, "webhook url")
        self.notify_good_inbound = st.bool(DN, "notify good inbound")
        self.ping_good_inbound = st.bool(DN, "ping everyone on good inbounds")
        self.notify_completed = st.bool(DN, "notify completed trades")
        self.notify_values = st.bool(DN, "notify value changes")
        self.max_same_request = st.int(TV, "max same request item per run")
        balance = st.text(TV, "balance upgrade downgrade").lower()
        if balance not in ("balanced", "off"):
            raise ValueError(f"[{TV}] balance upgrade downgrade must be balanced or off, got {balance!r}")
        self.balance_kinds = balance == "balanced" and len(self.kinds) > 1

        # an inbound is "good" when its gain is inside these bands (blank max = no upper limit)
        def top(key):
            v = st.opt_float(NT, key)
            return math.inf if v is None else v

        self.good_bands = {
            "upgrade": (st.float(NT, "notifier upgrade min"), top("notifier upgrade max")),
            "downgrade": (st.float(NT, "notifier downgrade min"), top("notifier downgrade max")),
        }
        # sales checks (sales.py); blank or 0 turns that check off
        self.min_best_price_ratio = st.opt_float(PD, "minimum best price to rap ratio") or 0
        self.min_recent_sale_ratio = st.opt_float(PD, "minimum recent sale ratio") or 0
        self.max_recent_rise = (st.opt_float(PD, "maximum recent price rise pct") or 0) / 100
        self.min_daily_sales = st.opt_float(FI, "minimum daily sales of request item") or 0
        self.match_own_sales = st.bool(FI, "match daily sales to your items")
        self.match_sales_cap = st.opt_float(FI, "highest daily sales to match") or 0
        self.small_share = (st.opt_float(FI, "small item share pct") or 0) / 100
        self.small_best_price_ratio = st.opt_float(PD, "small item min best price to rap ratio") or 0

        # outbound canceller
        self.cancel_enabled = st.bool(OS, "enable outbound canceller")
        self.cancel_not_owned = st.bool(OS, "cancel when item not owned")
        self.cancel_projected = st.bool(OS, "cancel when item turns projected")
        self.cancel_only_bot = st.bool(OS, "only cancel trades the bot sent")
        self.cancel_every = max(1.0, st.float(OS, "check outbound every minutes")) * 60
        self.cancel_cooldown = st.float(OS, "cancel cooldown seconds")
        self.cancel_adaptive = st.bool(OS, "adaptive cancel floor")
        self.cancel_offsets = {"upgrade": st.float(OS, "adaptive floor upgrade offset"),
                               "downgrade": st.float(OS, "adaptive floor downgrade offset")}
        self.cancel_fixed = {"upgrade": st.float(OS, "outbound cancel min upgrade pct"),
                             "downgrade": st.float(OS, "outbound cancel min downgrade pct")}

        # settings that are each fine alone but defeat each other together
        if self.cancel_enabled and not self.cancel_adaptive:
            for kind in self.kinds:
                lo = self.widest(kind)[0]
                if self.cancel_fixed[kind] > lo:
                    raise ValueError(
                        f"[{OS}] outbound cancel min {kind} pct ({self.cancel_fixed[kind]:g}) is above the lowest "
                        f"{kind} gain you send at ({lo:g}), so the bot would cancel its own trades. Lower it to "
                        f"{lo:g} or less, or turn 'adaptive cancel floor' on")
        if self.auto_accept:
            for kind, (lo, hi) in self.accept_bands.items():
                good_lo, good_hi = self.good_bands[kind]
                if lo > hi:
                    raise ValueError(f"[{AA}] accept {kind} min {lo:g} is above its max {hi:g}")
                if hi < good_lo or lo > good_hi:
                    raise ValueError(
                        f"[{AA}] the accept {kind} range ({lo:g} to {hi:g}) lies outside the good inbound {kind} "
                        f"range ({good_lo:g} to {good_hi:g}), so no {kind} could ever be auto-accepted: only good "
                        f"inbounds are considered. Make the two ranges overlap")

        self.counter = st.bool(IS, "counter trades")
        self.dont_counter_wins = st.bool(IS, "dont counter wins")
        self.counter_robux_inbounds = st.bool(IS, "counter robux inbounds")
        self.max_counters_per_user = st.int(IS, "max counters per user")
        self.counter_reset_hours = st.float(IS, "counter reset hours")
        self.decline_bad = st.bool("Auto-decline", "decline bad inbounds")
        self.decline_below = st.float("Auto-decline", "decline below pct")

    @staticmethod
    def _band(lo, hi, name):
        if lo > hi:
            raise ValueError(f"{name} band: min {lo} is above max {hi}")
        if lo <= -100:
            raise ValueError(f"{name} band: min must be above -100%")
        return lo, hi

    def cancel_floor(self, kind, rap_sum):
        """Gain % below which an open outbound of this shape gets cancelled: the band you'd send it at,
        minus the leeway offset (adaptive), or the fixed floor."""
        if self.cancel_adaptive:
            return self.band_for(kind, rap_sum)[0] - self.cancel_offsets[kind]
        return self.cancel_fixed[kind]

    def is_acceptable(self, kind, gain):
        lo, hi = self.accept_bands[kind]
        return lo <= gain <= hi

    def is_good(self, kind, gain):
        lo, hi = self.good_bands[kind]
        return lo <= gain <= hi

    def band_for(self, kind, rap_sum):
        for top, bands in self.tiers:
            if rap_sum <= top:
                return bands[kind]
        return self.bands[kind]

    def kind_order(self, sent):
        """Kinds to search, in turn: with balancing, the one sent less (Counter `sent`) first, alone, so a
        trader who could take either gets the one that's behind; otherwise every kind at once."""
        if not self.balance_kinds:
            return [self.kinds]
        return [(k,) for k in sorted(self.kinds, key=lambda k: (sent[k], random.random()))]

    def all_bands(self, kind):
        """Every distinct gain band a trade of this kind can fall under: one per RAP-sum tier, plus the plain band
        when the tiers don't cover every size."""
        bands = [b[kind] for _, b in self.tiers]
        if not self.tiers or self.tiers[-1][0] != math.inf:
            bands.append(self.bands[kind])
        return list(dict.fromkeys(bands))

    def widest(self, kind):
        bands = [self.bands[kind]] + [b[kind] for _, b in self.tiers]
        return min(b[0] for b in bands), max(b[1] for b in bands)

    # ---- items ----

    def offerable(self, inst, item, held):
        """Whether this copy of yours may go in a trade; held is held_back(your inventory)."""
        return (item is not None and item.worth > 0 and not inst["on_hold"] and inst["ciid"] not in held
                and not self.kept_by_worth(item))

    def kept_by_worth(self, item):
        """Whether your 'never offer items worth less/more than' limits keep this item of yours out of trades."""
        return not self.offer_worth_min <= item.worth <= self.offer_worth_max

    def could_rise(self, item):
        """Whether Rolimons' numbers allow this item to be rising: valued, not projected (its RAP above value is
        the projection, not a raise on the way), RAP above or near its value. With RAP above value it is; at or
        under it, its sales in the last 24 hours decide (sales.SalesChecker.rising). Never an item with a custom value: that
        value is your own call, so sales above it say nothing about Rolimons raising it (and an item you priced
        low to move would otherwise be the one kept)."""
        return item.valued and not item.custom and not item.projected and item.rap >= item.value - self.rising_gap

    def declines(self, kind, gain):
        """Whether Auto-decline turns down an inbound of this kind and gain %: below your decline line, and
        below where a good inbound of that kind starts (so a line set too high never declines a good one)."""
        return self.decline_bad and gain < min(self.decline_below, self.good_bands[kind][0])

    def held_back(self, instances):
        """The ciids of your copies the NFT list keeps out of every trade: all copies of an "ID" entry, N copies of
        an "ID:N" one. Copies on hold are counted as kept first (they can't be traded anyway), then the lowest
        serials, so the same copies stay kept from one check to the next and only spare copies are ever offered."""
        copies = {}
        for inst in instances:
            if inst["asset_id"] in self.nft:
                copies.setdefault(inst["asset_id"], []).append(inst)
        held = set()
        for aid, insts in copies.items():
            keep = self.nft[aid]
            insts.sort(key=lambda i: (not i["on_hold"], i.get("serial") or math.inf, str(i["ciid"])))
            held.update(i["ciid"] for i in (insts if keep is None else insts[:keep]))
        return held

    def request_reject(self, item, asset_type):
        """Why this item may not be asked for, or None if it may."""
        if item is None:
            return "not on Rolimons"
        if item.asset_id in self.nfr:
            return "on your NFR list"
        if item.projected:
            return "projected"
        if item.rare and not self.trade_for_rares:
            return "rare"
        if item.hyped and not item.custom and not self.trade_for_hyped:  # a custom value is yours to trust
            return "hyped"
        if asset_type == FACE and not self.trade_for_faces:
            return "face"
        if asset_type == GEAR and not self.trade_for_gears:
            return "gear"
        if item.trend != -1 and item.trend < self.min_trend:
            return f"trend {item.trend} below {self.min_trend}"
        if item.valued:
            if not self.include_valued:
                return "valued items excluded"
            # demand and value-above-RAP are about trusting Rolimons' value; a custom value is yours to trust
            if not item.custom and item.demand < self.min_demand:
                return f"demand {item.demand} below {self.min_demand}"
            if item.value < self.min_value_item:
                return f"value {item.value} below {self.min_value_item:g}"
            if self.max_rap_valued is not None and item.rap > self.max_rap_valued:
                return f"RAP {item.rap} above {self.max_rap_valued:g}"
            if (not item.custom and self.max_value_above_rap_pct is not None
                    and item.value > item.rap * (1 + self.max_value_above_rap_pct / 100)):
                return f"value more than {self.max_value_above_rap_pct:g}% above RAP"
            if not item.custom and self.max_value_above_rap and item.value - item.rap > self.max_value_above_rap:
                return f"RAP more than {self.max_value_above_rap:g} below value"
        else:
            if not self.include_unvalued:
                return "unvalued items excluded"
            if item.rap < self.min_rap_item:
                return f"RAP {item.rap} below {self.min_rap_item:g}"
            if self.max_rap_unvalued is not None and item.rap > self.max_rap_unvalued:
                return f"RAP {item.rap} above {self.max_rap_unvalued:g}"
        return None

    # ---- trades ----

    def shape_ok(self, kind, n_give, n_get):
        give, get = self.shapes.get(kind, ((), ()))
        return n_give in give and n_get in get

    def check(self, give, get, kind):
        """The Trade if give-for-get is a sendable trade of this shape, else None."""
        if not self.shape_ok(kind, len(give.pairs), len(get.pairs)):
            return None
        if len(give.pairs) == len(get.pairs) and ("upgrade" if get.top > give.top else "downgrade") != kind:
            return None
        wrong = self.focus["upgrade" if kind == "downgrade" else "downgrade"]
        if wrong and not wrong.isdisjoint(give.asset_ids):
            return None  # gives an item kept for the other kind of trade
        if self.strict_centerpiece:
            pct = self.centerpiece_pct[kind] / 100
            if kind == "downgrade" and get.top > pct * give.top:
                return None  # their main item rivals yours: not really a downgrade for them to take
            if kind == "upgrade" and give.top > pct * get.top:
                return None
        rap_sum = give.rap + get.rap
        if self.rap_sum_min is not None and rap_sum < self.rap_sum_min:
            return None
        if self.rap_sum_max is not None and rap_sum > self.rap_sum_max:
            return None
        rap_gain = get.rap - give.rap
        if self.rap_gain_min is not None and rap_gain < self.rap_gain_min:
            return None
        if self.rap_gain_max is not None and rap_gain > self.rap_gain_max:
            return None
        lo, hi = self.band_for(kind, rap_sum)
        gain = (get.worth - give.worth) / give.worth * 100
        if not lo <= gain <= hi:
            return None
        return Trade(give, get, kind, gain, 1.0 if hi == lo else (gain - lo) / (hi - lo))


AD_AUTO = "auto"  # in a trade ad's item list: a slot the bot fills with an item it picks
AD_TAGS = ("any", "demand", "rares", "robux", "upgrade", "downgrade", "rap", "wishlist", "projecteds", "adds")


def _or_inf(v):
    return math.inf if v is None else v


def _nft_list(text):
    """The NFT setting, {asset id: copies to keep, None = every copy}: "ID" keeps every copy of that item,
    "ID:N" keeps N copies and lets the rest be traded. Raises ValueError on anything else."""
    out = {}
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        aid, colon, keep = (x.strip() for x in part.partition(":"))
        if not aid.isdigit() or (colon and not keep.isdigit()):
            raise ValueError(f"Never offer (NFT): {part!r} should be an item ID, or ID:copies to keep "
                             f"(like 10159600649:1)")
        out[aid] = int(keep) if colon else None
    return out


def _combos(pairs, size):
    """Combos of `size` pairs, skipping ones that are the same set of assets as one already yielded."""
    seen = set()
    for combo in itertools.combinations(pairs, size):
        key = tuple(sorted(i.asset_id for _, i in combo))
        if key not in seen:
            seen.add(key)
            yield combo


def build_offers(rules, pairs):
    """{give size: (sides sorted by worth, their worths)} from your offerable (instance, Item) pairs."""
    if len(pairs) > MAX_OFFER_ITEMS:  # items to trade away first and focus items are always kept in the sample
        first = [p for p in pairs if p[1].asset_id in rules.give_first][:MAX_OFFER_ITEMS]
        rest = [p for p in pairs if p[1].asset_id not in rules.give_first]
        pairs = first + random.sample(rest, min(len(rest), MAX_OFFER_ITEMS - len(first)))
    out = {}
    for n in rules.give_sizes:
        sides = sorted((Side.of(c) for c in _combos(pairs, n)), key=lambda s: s.worth)
        out[n] = (sides, [s.worth for s in sides])
    return out


def offers_giving(offers, asset_ids):
    """The offer index cut down to sides that give at least one of these items."""
    out = {}
    for n, (sides, _) in offers.items():
        keep = [s for s in sides if any(a in asset_ids for a in s.asset_ids)]
        if keep:
            out[n] = (keep, [s.worth for s in keep])
    return out


def request_worth_ranges(rules, offers):
    """{kind: [(low, high)]}, one per offer side that can make a trade of that kind: the worth of one
    asked-for item that could be part of a trade with it, at most a whole get side, at least an
    average-sized item of its smallest get side. Owners of items outside these rarely hold a trade that
    fits, so they make poor candidates. The RAP-sum limits use worth in place of the get side's RAP,
    so these are a guide."""
    out = {kind: set() for kind in rules.kinds}
    for s, (sides, _) in offers.items():
        for kind in rules.kinds:
            sizes = [g for g in rules.get_sizes if rules.shape_ok(kind, s, g)]
            if not sizes:
                continue
            band_lo, band_hi = rules.widest(kind)
            pct = rules.centerpiece_pct[kind] / 100 if rules.strict_centerpiece else None
            for side in sides:
                low = max(side.worth * (1 + band_lo / 100), (rules.rap_sum_min or 0) - side.rap)
                high = min(side.worth * (1 + band_hi / 100), (rules.rap_sum_max or math.inf) - side.rap)
                if low > high:
                    continue
                if pct is not None and kind == "upgrade" and pct * high < side.top:
                    continue  # no get side in the band can outsize your biggest item enough
                if pct is not None and kind == "downgrade":
                    high = min(high, pct * side.top)  # every item you get must stay under your biggest
                if low / max(sizes) <= high:
                    out[kind].add((low / max(sizes), high))
    return {kind: sorted(r) for kind, r in out.items()}


def evaluate(give_pairs, get_pairs):
    """(kind, gain %) of an existing trade, e.g. an inbound. None if an item has no Rolimons data
    or our side is worth nothing. Robux is not counted."""
    if not give_pairs or not get_pairs or any(it is None for _, it in give_pairs + get_pairs):
        return None
    give, get = Side.of(give_pairs), Side.of(get_pairs)
    if give.worth <= 0:
        return None
    n_give, n_get = len(give_pairs), len(get_pairs)
    kind = ("upgrade" if n_give > n_get else "downgrade" if n_give < n_get
            else "upgrade" if get.top > give.top else "downgrade")
    return kind, (get.worth - give.worth) / give.worth * 100


def pick_trade(rules, offers, their_pairs, requested, target=None, kinds=None, want=None):
    """A trade asking for some of their_pairs, or None if none fits. Its gain lands as close as
    possible to `target` inside its band (0 = band min, 1 = band max); random when None, so the
    asks spread across the band instead of always demanding the most.
    requested: Counter of asset ids already asked for this run (for 'max same request item per run').
    kinds: the trade kinds to consider (default: every kind the trade mode allows).
    want: asset ids; when given, only a trade asking for at least one of them will do."""
    target = random.random() if target is None else target
    kinds = rules.kinds if kinds is None else kinds
    # items worth more than any get side could be never fit, so they mustn't take up the top slots
    top_hi = max(rules.widest(k)[1] for k in kinds)
    cap = max((w[-1] for _, w in offers.values() if w), default=0) * (1 + top_hi / 100)
    want = want or ()
    their_pairs = sorted((p for p in their_pairs if p[1].worth <= cap),  # wanted ones are never cut; same worth: the higher RAP first
                         key=lambda p: (p[1].asset_id in want, p[1].worth, p[1].rap), reverse=True)[:MAX_REQUEST_ITEMS]
    deadline = time.monotonic() + USER_TIME_LIMIT
    best, best_miss = None, math.inf
    for g in rules.get_sizes:
        for combo in _combos(their_pairs, g):
            if time.monotonic() > deadline or best_miss < 0.02:
                return best
            get = Side.of(combo)
            if want and not any(a in want for a in get.asset_ids):
                continue
            if get.valued_worth < rules.min_valued_portion * get.worth:
                continue
            if rules.max_same_request > 0 and any(
                    requested[a] + n > rules.max_same_request for a, n in Counter(get.asset_ids).items()):
                continue
            for s in rules.give_sizes:
                sides, worths = offers.get(s, ((), ()))
                shapes = ["upgrade"] if s > g else ["downgrade"] if s < g else ["upgrade", "downgrade"]
                for kind in shapes:
                    if kind not in kinds or not rules.shape_ok(kind, s, g):
                        continue
                    # one window per band (each RAP-sum tier has its own): a window centred on the widest of
                    # them would sit where a narrower tier's band never reaches, and miss every trade in it
                    for lo, hi in rules.all_bands(kind):
                        i = bisect.bisect_left(worths, get.worth / (1 + hi / 100))
                        j = bisect.bisect_right(worths, get.worth / (1 + lo / 100))
                        if j - i > MAX_PER_BAND:
                            # too many to check: centre the window on the give worth that hits the target gain
                            aim = get.worth / (1 + (lo + target * (hi - lo)) / 100)
                            k = bisect.bisect_left(worths, aim, i, j)
                            i = max(i, min(k - MAX_PER_BAND // 2, j - MAX_PER_BAND))
                            j = i + MAX_PER_BAND
                        for give in sides[i:j]:
                            t = rules.check(give, get, kind)
                            if t and abs(t.score - target) < best_miss:
                                best, best_miss = t, abs(t.score - target)
    return best
