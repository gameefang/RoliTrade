"""The trade bot. Each enabled account runs two threads: one finds traders and sends them trades,
the other watches inbound and completed trades (Discord alerts, auto-counters)."""
import json
import logging
import math
import os
import random
import sys
import threading
import time
from collections import Counter, deque
from logging.handlers import RotatingFileHandler

import requests

import accounts
import cloud
import cloudsync
import engine
import tradecard
import twostep
from config import DATA_DIR, ROOT, Settings, load_json, save_json
from owners import OwnerIndex
from roblox_api import CodeRejected, RateLimited, RobloxBusy, RobloxClient, RobloxError, VerificationRequired
from rolimons import Busy, Rolimons
from routility import DAILY_CAP as ROUTILITY_DAILY_CAP, RoUtility
from sales import SalesChecker

FRESH_CANDIDATES = 400       # a cycle lines up at most this many traders not checked recently ...
MATCH_SECONDS = 60           # ... spending at most this long matching item owners against your offers
NO_FIT_SECONDS = 24 * 3600   # someone checked with no trade that fits is passed over this long

IDLE_SECONDS = 120           # wait when a cycle found nobody to trade
CAP_RETRY_SECONDS = 3600     # wait after Roblox refuses a send or counter with 429
INVALID_ITEMS = 26           # Roblox's error code for a trade naming items a side doesn't have (fieldData lists them)
INBOUND_POLL_SECONDS = 60    # how often inbound and completed trades are checked
HUNT_POLL_SECONDS = 1        # anti-double trade: how often the inbound list is read (doubled, up to 30, when Roblox says 429)
HUNT_RECHECK_SECONDS = 30    # anti-double trade: how often the settings are re-read, so turning it off is noticed
ROBUX_KEPT = 0.7             # the share of Robux in a trade that reaches you (Roblox keeps 30%)
STALE_VALUES_SECONDS = 1200  # Rolimons unreachable this long: nothing is sent, countered, accepted or cancelled on old values
COUNTER_GAP_SECONDS = 1800   # the same person is never countered twice within this long (two bots would loop)
INVENTORY_REFRESH_SECONDS = 600  # mid-cycle, re-read your inventory and settings at least this often
AD_DAILY_CAP = 50               # trade ads per account per 24 hours (Rolimons allows about 55)
# trade ad sites: (name, the seen-file key of its post times, daily cap per account)
AD_SITES = {"rolimons": ("Rolimons", "ads", AD_DAILY_CAP), "routility": ("RoUtility", "routility_ads", ROUTILITY_DAILY_CAP)}
VALUE_WATCH_SECONDS = 600       # how often your items' Rolimons values are compared with the last check
INBOUND_LOG_SECONDS = 600        # an unchanged inbound watch is logged at most this often
SKIP_LOG_SECONDS = 3 * 3600      # "Not asking for <item>" is logged at most this often per item
MISSING_SWEEP_SECONDS = 600      # how often open inbounds are re-checked for items that have since gone
RADAR_REFRESH_SECONDS = 1800     # how often Accept Radar's shared accepter list is fetched again
ACTIVITY_KEEP = 5000             # activity records kept besides completed trades (those are kept for good)
SHARED_PREFETCH = 4000           # owners per cycle whose Rolimons info is asked of the server before matching
SHARED_PLAYER_SECONDS = 86400    # the server's Rolimons info for a trader is used instead of a lookup while this fresh
MAX_PLAYER_REPORTS = 1000        # own Rolimons lookups held for the server at most (sent with the next fetch)
AUTO_PICK_TRIES = 40               # random picks tried for a trade ad's bot-picked ask, keeping the closest
AUTO_PICK_BAND = (0.85, 1.10)      # a bot-picked ask is good once it adds up to this share of what the ad offers
AD_POLL_SECONDS = 90             # how often Rolimons' recent trade ads are read (each read covers the last few minutes)
AD_KEEP_SECONDS = 1800           # a trade ad counts as current this long after it was posted
ACTIVE_DAYS = (1, 3)             # owners online within 1 day are checked first, then within 3 days, then the rest
DAY = 86400
SENDS = ("sent", "counter")  # activity types for trades the bot made (only "sent" counts toward the daily cap)

log = logging.getLogger("tradebot")


class _UiLog(logging.Handler):
    """Keeps recent log lines in memory for the dashboard."""

    def __init__(self):
        super().__init__()
        self.lines, self.next_id = deque(maxlen=1000), 0

    def emit(self, record):  # logging holds self.lock around emit()
        self.lines.append((self.next_id, self.format(record)))
        self.next_id += 1

    def since(self, last_id):
        with self.lock:
            return [(i, line) for i, line in self.lines if i > last_id]


ui_log = _UiLog()


def setup_logging():
    os.makedirs(os.path.join(ROOT, "logs"), exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%H:%M:%S")
    fh = RotatingFileHandler(os.path.join(ROOT, "logs", "rolitrade.log"), maxBytes=5_000_000, backupCount=3, encoding="utf8")
    fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    ui_log.setFormatter(fmt)
    handlers = [fh, ui_log]
    if sys.stderr:  # the windowed exe has no console
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        handlers.append(sh)
    for h in handlers:
        log.addHandler(h)
    log.setLevel(logging.INFO)


def settings_summary(rules):
    """Log lines describing the trade rules a run starts with, so you can check them before anything is sent."""
    def band(b):
        return f"{b[0]:g} to {b[1]:g}%"

    def rng(r):
        return f"{r.start}" if len(r) == 1 else f"{r.start}-{r.stop - 1}"

    kinds = {"both": "upgrades and downgrades", "upgrade": "upgrades only", "downgrade": "downgrades only"}[rules.mode]
    lines = [f"Trading {kinds}, " + "; ".join(f"{k}s give {rng(g)} item(s) for {rng(t)}"
                                               for k, (g, t) in rules.shapes.items()) + "."]
    if rules.tiers:
        lines.append("Gain bands by trade size (total RAP of both sides):")
        prev = 0
        for top, bands in rules.tiers:
            size = f"over {prev:,.0f}" if top == float("inf") else f"up to {top:,.0f}"
            lines.append(f"  {size:<16} upgrade {band(bands['upgrade']):<16} downgrade {band(bands['downgrade'])}")
            prev = top
    else:
        lines.append(f"Gain bands: upgrade {band(rules.bands['upgrade'])}, downgrade {band(rules.bands['downgrade'])}.")
    limits = [f"at most {rules.max_per_run} trades this run", f"{rules.daily_cap or 'no limit'} a day",
              f"{rules.send_delay:g}s apart"]
    lines.append("Limits: " + ", ".join(limits) + ".")
    asks = [w for w, on in (("valued items", rules.include_valued), ("RAP-only items", rules.include_unvalued)) if on]
    lines.append(f"Asking for {' and '.join(asks) or 'nothing (both item kinds are off)'}"
                 f"{f', never {len(rules.nfr)} NFR item(s)' if rules.nfr else ''}"
                 f"{f'; never offering {len(rules.nft)} NFT item(s)' if rules.nft else ''}.")
    for kind, ids in rules.focus.items():
        if ids:
            lines.append(f"Focus: {len(ids)} item(s) only go out in {kind}s, and are tried first.")
    lines.append(f"Inbound: counters {'on' if rules.counter else 'off'}, outbound canceller "
                 f"{'on' if rules.cancel_enabled else 'off'}. Change any of this on the Settings page.")
    return lines


class JsonStore:
    """A JSON value in data/, saved atomically. Callers hold .lock while reading or changing .data."""

    def __init__(self, name, default):
        self.path = os.path.join(DATA_DIR, name)
        self.lock = threading.RLock()
        self.data = load_json(self.path, default)

    def save(self):
        with self.lock:
            try:
                save_json(self.path, self.data)
            except OSError as e:  # disk full, folder gone read-only...: keep trading, the next save tries again
                log.warning(f"Couldn't save {os.path.basename(self.path)} ({e}).")


class Bot:
    def __init__(self):
        self.rolimons = Rolimons()
        self.activity = JsonStore("activity.json", [])      # [{ts, type: sent|counter|good_inbound|completed, ...}]
        self.scanned = JsonStore("scanned_users.json", {})   # {user_id: ts}, shared by all accounts
        self.types = JsonStore("asset_types.json", {})       # {asset_id: assetTypeId}
        self.values = JsonStore("value_watch.json", {})      # {account_id: {asset_id: [value, projected]}}
        self.seen = JsonStore("seen_trades.json", {})        # {account_id: {inbound, notified, completed: [trade ids]}}
        self.sales = SalesChecker(log, self.rolimons)        # projected / possibly-inflated verdicts, cached
        self.owners = OwnerIndex(log)                        # who owns the items you may ask for, cached
        self.prompts = twostep.CodePrompts()                 # 2-step codes waiting to be typed on the dashboard
        self.codes = twostep.AuthenticatorCodes()            # 2-step codes made from saved secrets
        self.stop_event = threading.Event()
        self.threads = []
        self.status = {}                                    # {account name: {"trading": str, "inbound": str}}
        self.sandbox = False                                # the run on now (or the last one) is a sandbox run: see start()
        self.sandbox_trades = []                            # what the latest sandbox run would have sent, as activity records; never saved
        self._sandbox_seen = set()                          # user ids a sandbox run found a trade for, so it moves on to others
        self.doing = {}                                     # {account name: "finding" | "sending" | None}: its trade loop, in a word (see _status)
        self._inbound_logged = {}                           # {account name: when the inbound watch was last logged}
        self._counter_retry_at = {}                         # {account name: when counters may be tried after a 429}
        self._skip_logged = {}                              # {asset id: when "Not asking for" was last logged}, and {("hold", asset id): ...} for "Keeping"
        self._next_ad = {}                                  # {(account name, site): when its next trade ad may go up}
        self._no_fit = {}                                   # {user id: when checked and no trade fit}, this session
        self._radar = (0.0, set())                          # (when fetched, user ids who accepted any RoliTrade lately)
        self._radar_lock = threading.Lock()
        self._inbound_details = {}                          # {account name: {trade id: trade details}}: open inbounds, for the missing-item sweep
        self._outbound_details = {}                         # the same for open outbounds, for the canceller
        self._shared = {}                                   # {user id: Rolimons info from the server, with "at"}
        self._player_reports = {}                           # {user id: Rolimons info this bot looked up}, to share
        self._shared_lock = threading.Lock()
        self._ads, self._ads_at = {}, 0.0                   # {user id: their newest Rolimons trade ad}, when last read
        self._ads_lock = threading.Lock()

    # ---- control ----

    @property
    def running(self):
        return any(t.is_alive() for t in self.threads)

    def start(self, mode="trade"):
        """Start every enabled account. mode "trade" sends trades and handles inbounds;
        "inbound" only handles inbounds (alerts, counters, the outbound canceller) and sends nothing new;
        "sandbox" searches for trades exactly as "trade" does but sends none: each is kept in sandbox_trades for
        the Sandbox page instead. A sandbox run touches nothing on Roblox (no sends, and no inbound handling, so no
        counters, accepts, declines, cancels or trade ads), leaves your history and daily cap alone, and doesn't
        mark the traders it found as checked, so a real run can still trade with them."""
        if self.running:
            return "Already running."
        accs = [a for a in accounts.load() if a["enabled"]]
        if not accs:
            return "No enabled accounts. Add one on the Accounts page."
        try:
            rules = engine.Rules(Settings())  # fail fast on a bad setting
        except (ValueError, KeyError) as e:
            return f"Fix this setting first: {e}"
        self.stop_event.clear()
        self._run = {}  # {account name: {"sent": trades sent this run, "requested": Counter of items asked for}}
        self._hunting = {}  # {account name: {"seen": trade ids already judged, "gap": seconds between polls}}, anti-double trade
        self.sandbox, self._sandbox_seen = mode == "sandbox", set()
        own_ids = {str(a["user_id"]) for a in accounts.load()}
        parts = [] if self.sandbox else [("inbound", self._inbound_loop)]
        if mode != "inbound":
            parts.insert(0, ("trading", self._trade_loop))
            for line in settings_summary(rules):
                log.info(line)
        else:
            for a in accs:
                self._status(a["name"], "Off: started in background-only mode.", "trading")
        if self.sandbox:
            self.sandbox_trades = []
            log.info("Sandbox run: nothing is sent. The trades it would send are listed on the Sandbox page.")
            for a in accs:
                self._status(a["name"], "Off: a sandbox run handles no inbounds.", "inbound")
        self.threads = [threading.Thread(target=self._run_part, args=(a, part, loop, own_ids), daemon=True)
                        for a in accs for part, loop in parts]
        for t in self.threads:
            t.start()
        what = {"inbound": " in background-only mode (no new trades are sent)",
                "sandbox": " in sandbox mode (nothing is sent)"}.get(mode, "")
        return f"Started {len(accs)} account(s){what}."

    def stop(self):
        self.stop_event.set()
        return "Stopping after the current step."

    def sent_this_window(self, account_id):
        """Sends counting toward the daily cap. A window opens with the first send and lasts 24 hours;
        when it ends the whole cap resets at once and the next send opens a new window."""
        with self.activity.lock:
            sends = sorted((s for s in self.activity.data if s["account_id"] == account_id and s["type"] == "sent"),
                           key=lambda s: s["ts"])
        start = None
        for s in sends:
            if start is None or s["ts"] >= start + DAY:
                start = s["ts"]
        if start is None or time.time() >= start + DAY:
            return []
        return [s for s in sends if s["ts"] >= start]

    def kinds_this_window(self, account_id):
        """Counter of upgrades and downgrades sent in the current daily-cap window (in a sandbox run: that it
        would have sent, so the upgrade/downgrade balance plays out as it would for real)."""
        if self.sandbox:
            return Counter(s["kind"] for s in list(self.sandbox_trades) if s["account_id"] == account_id)
        return Counter(s["kind"] for s in self.sent_this_window(account_id))

    def recent_activity(self, n=40, since=None):
        """The newest n activity records, newest first, or (with since) every record from that time on."""
        with self.activity.lock:
            if since is None:
                return list(reversed(self.activity.data[-n:]))
            return sorted((r for r in self.activity.data if r["ts"] >= since), key=lambda r: r["ts"], reverse=True)

    def counts_last_day(self):
        """{activity type: count} over the last 24 hours, all accounts."""
        cutoff = time.time() - DAY
        with self.activity.lock:
            return Counter(s["type"] for s in self.activity.data if s["ts"] > cutoff)

    # ---- running one part of one account ----

    def _set(self, name, text, part="trading", doing=None):
        """Update the dashboard status and log it."""
        self._status(name, text, part, doing)
        log.info(f"[{name}] {text}")

    def _status(self, name, text, part="trading", doing=None):
        """Update the dashboard status only (for frequent progress that would flood the log).
        doing: "finding" (traders) or "sending" (trades) when that's what this trading status means, for the
        Discord presence. Every other trading status (waiting, paused, stopped) clears it."""
        self.status.setdefault(name, {})[part] = text
        if part == "trading":
            self.doing[name] = doing

    def _run_part(self, acc, part, loop, own_ids):
        name = acc["name"]
        try:
            try:
                cookie = accounts.cookie_of(acc)
            except OSError:
                self._set(name, "Stopped: this account's saved login can't be read here (it was saved on another PC or "
                                "Windows user). Sign in again on the Accounts page.", part)
                return
            client = RobloxClient(cookie, self._code_source(acc, part))
            elig = None
            while elig is None:
                try:
                    client.login()
                    elig = client.can_trade()
                except (requests.RequestException, RobloxBusy) as e:
                    self._set(name, f"Couldn't reach Roblox to log in ({e.__class__.__name__}), retrying in 1 min.", part)
                    if self.stop_event.wait(60):
                        return
            if not elig.get("canTrade"):
                self._set(name, f"Roblox says this account can't trade ({elig.get('tradeEligibility')}). Stopped.", part)
                return
            while not self.stop_event.is_set():
                try:
                    loop(client, name, own_ids)
                    return
                except requests.RequestException as e:
                    self._set(name, f"Network error ({e.__class__.__name__}), retrying in 1 min.", part)
                    self.stop_event.wait(60)
                except RobloxBusy:
                    self._set(name, "Roblox isn't answering (server errors or rate limits), retrying in 5 min.", part)
                    self.stop_event.wait(300)
                except VerificationRequired:
                    raise
                except RobloxError as e:
                    if e.status is None or e.status == 401:  # a dead cookie or an account that can't trade: stop
                        raise
                    self._set(name, f"Roblox refused a request ({e}). Trying again in 5 min.", part)
                    self.stop_event.wait(300)
        except CodeRejected as e:
            log.warning(f"[{name}] Roblox's answer to the 2-step code: {e.__cause__}")
            if e.media != "authenticator":
                fix = "Double-check you typed the newest code Roblox sent"
            elif next((a for a in accounts.load() if a["user_id"] == acc["user_id"]), acc).get("secret_enc"):
                fix = ("Double-check the authenticator secret saved for this account on the Accounts page (remove it and "
                       "save the setup key again: the code shown after saving should match your authenticator app), and "
                       "sync your Windows clock (Windows Settings > Time & language > Date & time > Sync now)")
            else:
                fix = "Double-check you typed the newest code from your authenticator app (it changes every 30 seconds)"
            self._set(name, f"Stopped: {e} {fix}, then start again.", part)
        except VerificationRequired as e:
            self._set(name, f"Stopped: {e} Add the account's authenticator secret on the Accounts page "
                            f"(or type the code on the Dashboard when asked), then start again.", part)
        except RobloxError as e:
            self._set(name, f"Stopped: {e}", part)
        except (ValueError, KeyError) as e:
            self._set(name, f"Stopped: setting problem: {e}", part)
        except Exception:
            log.exception(f"[{name}] {part} crashed")
            self._status(name, "Stopped: crashed (see log).", part)
        finally:
            self.rolimons.save_cache()
            self.scanned.save()
            if self.stop_event.is_set():
                self._status(name, "Stopped.", part)

    def _code_source(self, acc, part):
        """Answers Roblox 2-step checks for this account: from the saved authenticator secret, else by
        waiting for you to type the code on the dashboard (with a Discord ping if a webhook is set)."""
        name = acc["name"]

        def source(media):
            current = next((a for a in accounts.load() if a["user_id"] == acc["user_id"]), acc)
            secret = accounts.secret_of(current)  # re-read, so a secret saved while running is used
            if secret and media == "authenticator":
                log.info(f"[{name}] Answering Roblox's 2-step check with your saved authenticator secret.")
                return self.codes.code(name, secret)
            where = {"authenticator": "your authenticator app", "email": "the email Roblox just sent",
                     "sms": "the text Roblox just sent"}[media]
            self._set(name, f"Roblox wants a 2-step code from {where}. Enter it on the Dashboard.", part)
            try:
                url = engine.Rules(Settings()).webhook
            except (ValueError, KeyError):
                url = ""
            if url:
                try:
                    requests.post(url, json={"content": f"🔐 **{name}**: Roblox wants a 2-step code from {where}. "
                                                        f"Enter it on the RoliTrade dashboard."}, timeout=15)
                except requests.RequestException:
                    pass
            code = self.prompts.ask(name, media, self.stop_event)
            if code:
                self._set(name, "2-step code received, carrying on.", part)
            return code

        return source

    # ---- outbound trading ----

    def _trade_loop(self, client, name, own_ids):
        uid = client.user_id
        run = self._run.setdefault(name, {"sent": 0, "requested": Counter()})  # kept across network retries
        sent_run, requested = run["sent"], run["requested"]
        sent = "found" if self.sandbox else "sent"  # a sandbox run's statuses never say a trade went out
        while not self.stop_event.is_set():
            rules = engine.Rules(Settings())  # re-read each cycle so saved settings apply
            if rules.anti_double:
                self._status(name, "Paused: Anti-double trade is on, so no trades are sent.")
                self.stop_event.wait(HUNT_RECHECK_SECONDS)
                continue
            if sent_run >= rules.max_per_run:
                self._set(name, f"Sandbox run finished: found {sent_run} trades to send, the 'max trades per run' limit."
                          if self.sandbox else
                          f"Sent {sent_run} trades, the 'max trades per run' limit. Inbounds are still watched.")
                return
            if not self.sandbox and not self._under_daily_cap(name, uid, rules):  # a sandbox run uses none of the cap
                continue  # waited a while: settings are re-read, so a raised cap is noticed
            items = self.rolimons.items()
            if self._values_stale(name, "trading"):
                continue
            offers, n_offer = self._offers(client, rules, items)
            if not offers:
                self._set(name, "No tradable items to offer (all on hold, NFT, outside your 'never offer' value limits, kept as "
                                "rising, or not on Rolimons). Retrying in 10 min.")
                self.stop_event.wait(600)
                continue
            self._set(name, f"Offering from {n_offer} item(s); "
                            f"{sum(len(v[0]) for v in offers.values())} offer combos. Finding traders...", doing="finding")

            # types known so far; each trader's items get looked up (and cached) before anything is asked for
            universe = [aid for aid, it in items.items() if rules.request_reject(it, self._type(aid)) is None]
            accepters = self._accepters(uid, rules)
            if rules.smart_targeting:
                self._refresh_radar(rules)
            candidates, fit = self._candidates(client, name, rules, items, universe, offers, own_ids, accepters, requested)
            log.info(f"[{name}] {len(universe)} items you may ask for ({fit}); "
                     f"{len(candidates)} traders not checked recently to check.")

            sent_cycle, built_at = 0, time.time()
            stats, total, i = Counter(), len(candidates), 0
            queue, queued, ads_at = deque(candidates), set(candidates), time.time()
            while queue:
                if self.stop_event.is_set() or sent_run >= rules.max_per_run:
                    break
                if time.time() - ads_at >= AD_POLL_SECONDS:
                    # people who posted a trade ad since the cycle began jump the queue: they're trading right now
                    new = [u for u in self._ad_matches(client, rules, items, offers, own_ids, accepters, requested)
                           if u not in queued]
                    queue.extendleft(reversed(new))
                    queued.update(new)
                    total, ads_at = total + len(new), time.time()
                their_id, i = queue.popleft(), i + 1
                if their_id in own_ids or their_id in rules.blocked or self._scanned_recently(their_id, rules, accepters):
                    stats["checked recently or blocked"] += 1
                    continue
                # live progress goes to the dashboard only; the log gets the summary when the cycle ends
                self._status(name, f"Searching: trader {i}/{total}, {sent_cycle} {sent} this cycle ({sent_run} this run). "
                                   f"So far: {_summary(stats)}.", doing="sending")
                # a cycle can run a long time: keep values, your inventory and settings current
                fresh = self.rolimons.items()  # Rolimons refreshes at most every 2 minutes
                if fresh is not items or time.time() - built_at > INVENTORY_REFRESH_SECONDS:
                    items, rules = fresh, engine.Rules(Settings())
                    offers, n_offer = self._offers(client, rules, items)
                    built_at = time.time()
                    if not offers or rules.anti_double:
                        break
                trade, why, info = self._trade_for(client, name, rules, items, offers, their_id, requested)
                if trade is None:
                    if why:  # None = stopped while waiting
                        stats[why] += 1
                    continue
                result = self._send(client, name, rules, their_id, (info or {}).get("name"), trade)
                if result == "capped":
                    break  # re-check the cap at the top of the loop
                if result != "sent":
                    stats["send failed"] += 1
                    if result == "stale":
                        built_at = 0  # your offers are rebuilt from your inventory before the next trader
                    else:
                        self._no_fit[their_id] = time.time()  # tried again tomorrow, not written off for days
                    # spaced like any send: Roblox answers a burst of refused sends with 429, which reads as the daily cap
                    self.stop_event.wait(rules.send_delay)
                    continue
                self._mark_scanned(their_id)
                self.scanned.save()  # so a crash right after can't have them sent a second trade
                stats[f"{sent} a trade"] += 1
                sent_run += 1
                run["sent"] = sent_run
                sent_cycle += 1
                for a in trade.get.asset_ids:
                    requested[a] += 1
                if self.sandbox:
                    continue  # no cap to reach, and no send to space out
                if rules.daily_cap and len(self.sent_this_window(uid)) >= rules.daily_cap:
                    break
                self.stop_event.wait(rules.send_delay)
            if not self.sandbox:  # a sandbox run's 'scanned users expiry days' must not decide who a real run forgets
                # entries past their expiry are never looked at again: drop them so the file and memory don't grow for ever
                cutoff, now = time.time() - rules.scanned_expiry_days * DAY, time.time()
                with self.scanned.lock:
                    self.scanned.data = {u: ts for u, ts in self.scanned.data.items() if ts > cutoff}
                # list() first: other accounts' threads add to this dict while it's being gone through
                self._no_fit = {u: ts for u, ts in list(self._no_fit.items()) if now - ts < NO_FIT_SECONDS}
                self.scanned.save()
            self.rolimons.save_cache()
            log.info(f"[{name}] Cycle finished: {sum(stats.values())}/{total} traders checked, {sent_cycle} {sent} "
                     f"({_summary(stats)}).")
            if sent_cycle == 0 and not self.stop_event.is_set():
                self._set(name, f"No trades this cycle ({sent} {sent_run} this run). Looking again in {IDLE_SECONDS // 60} min.")
                self.stop_event.wait(IDLE_SECONDS)

    def _values_stale(self, name, part):
        """True (after waiting a minute) while Rolimons has been unreachable for STALE_VALUES_SECONDS: trading on
        values that old could send, accept or cancel the wrong trades."""
        age = self.rolimons.age()
        if age < STALE_VALUES_SECONDS:
            return False
        self._status(name, f"Rolimons hasn't answered for {int(age // 60)} minutes, so item values may be out of date. "
                           f"Paused until it's back.", part)
        self.stop_event.wait(60)
        return True

    def _trade_details(self, client, name, trade_id, retry_429=True):
        """A trade's details, or None if Roblox wouldn't give them (the trade just ended, say): that one trade is
        skipped instead of stopping the account. An outage (RobloxBusy) still goes up to be waited out."""
        try:
            return client.trade(trade_id, retry_429)
        except (VerificationRequired, RobloxBusy, RateLimited):  # RateLimited: only with retry_429=False
            raise
        except RobloxError as e:
            log.warning(f"[{name}] Couldn't read trade {trade_id}: {e}")
            return None

    def _under_daily_cap(self, name, uid, rules):
        """True if the account is under its daily cap. Otherwise waits (5 minutes at most, so a changed cap is
        picked up) and returns False."""
        recent = self.sent_this_window(uid) if rules.daily_cap else []
        if len(recent) < rules.daily_cap or not rules.daily_cap:
            return True
        free_at = recent[0]["ts"] + DAY
        text = f"Daily cap of {rules.daily_cap} reached. Cap resets at {time.strftime('%H:%M', time.localtime(free_at))}."
        if self.status.get(name, {}).get("trading") != text:
            self._set(name, text)  # logged once, not on every re-check
        self.stop_event.wait(min(300, max(60, free_at - time.time())))
        return False

    def _offers(self, client, rules, items, mine=None):
        """(offer index, number of offerable items) from this account's inventory (fetched unless given)."""
        mine = client.tradable_items(client.user_id) if mine is None else mine
        held = rules.held_back(mine)
        pairs = [(i, items.get(i["asset_id"])) for i in mine]
        pairs = [(i, it) for i, it in pairs if rules.offerable(i, it, held) and not self._held_rising(rules, it)]
        return (engine.build_offers(rules, pairs) if pairs else {}), len(pairs)

    def _held_rising(self, rules, item):
        """Whether 'hold rising items' keeps this item of yours out of trades (said in the log once every few
        hours per item). Items you listed to trade away first or to focus on are never kept: your list wins."""
        if not rules.hold_rising or item.asset_id in rules.give_first:
            return False
        why = self.sales.rising(item, rules)
        if why and time.time() - self._skip_logged.get(("hold", item.asset_id), 0) >= SKIP_LOG_SECONDS:
            log.info(f"Keeping your {item.name}: it looks set to rise ({why}).")
            self._skip_logged[("hold", item.asset_id)] = time.time()
        return bool(why)

    def _pick_clean(self, client, rules, offers, pairs, requested, kinds=None):
        """pick_trade, re-picking without any asked-for item whose sales say no. An item that's a small part of
        what you'd get ('small item share pct') is judged leniently: its sales rate doesn't matter and its
        cheapest listing has a lower bar. Sales are only looked up for items in a candidate trade, so most
        inventories cost no extra calls. Trades giving away an item from 'items to trade away first' or a
        focus list are looked for before any other; within each of those, a downgrade asking for an item that
        looks set to rise comes first ('ask for rising items first')."""
        first = engine.offers_giving(offers, rules.give_first) if rules.give_first else None
        rising = rules.ask_rising and "downgrade" in (kinds or rules.kinds)
        for index in ([first] if first else []) + [offers]:
            t = ((self._pick_rising(client, rules, index, pairs, requested) if rising else None)
                 or self._pick_clean_from(client, rules, index, pairs, requested, kinds))
            if t is not None:
                return t
        return None

    def _pick_rising(self, client, rules, offers, pairs, requested):
        """A downgrade asking for at least one of their items that looks set to rise, or None. Rolimons' numbers
        pick the hopefuls for free; sales are only looked up for the ones in a trade that fits (which any trade's
        items get anyway), and a hopeful whose sales say otherwise is dropped and the pick made again."""
        hopefuls = {it.asset_id for _, it in pairs if rules.could_rise(it)}
        for _ in range(3):
            t = self._pick_clean_from(client, rules, offers, pairs, requested, ("downgrade",), hopefuls) if hopefuls else None
            if t is None:
                return None
            got = [it for _, it in t.get.pairs if it.asset_id in hopefuls]
            found = next(((it, why) for it in got if (why := self.sales.rising(it, rules))), None)
            if found:
                log.info(f"Picked a downgrade asking for {found[0].name}: it looks set to rise ({found[1]}).")
                return t
            hopefuls -= {it.asset_id for it in got}
        return None

    def _pick_clean_from(self, client, rules, offers, pairs, requested, kinds, want=None):
        for _ in range(4):
            t = engine.pick_trade(rules, offers, pairs, requested, kinds=kinds, want=want) if pairs else None
            if t is None:
                return None
            bad = {}
            floor = self._sales_floor(client, rules, t)
            for _, it in t.get.pairs:
                small = it.worth < rules.small_share * t.get.worth  # a small add-on is judged leniently
                v = self.sales.check(client, it, rules, small)
                if v.bad:
                    bad[it.asset_id] = f"{it.name}: {v.reason}"
                elif floor and not small:
                    rate = self.sales.daily_rate(client, it)
                    if rate is not None and rate < floor[0]:
                        bad[it.asset_id] = (f"{it.name}: sells {rate:.2f}/day, slower than your "
                                            f"{floor[1]} ({floor[0]:.2f}/day)" if floor[1] != "cap" else
                                            f"{it.name}: sells {rate:.2f}/day, under your {floor[0]:g}/day cap")
            if not bad:
                return t
            now = time.time()
            fresh = [why for aid, why in bad.items() if now - self._skip_logged.get(aid, 0) >= SKIP_LOG_SECONDS]
            if fresh:  # each item's reason is logged once every few hours, not on every trader
                log.info(f"Not asking for {'; '.join(fresh)}")
                self._skip_logged.update((aid, now) for aid in bad)
            pairs = [p for p in pairs if p[1].asset_id not in bad]
        return None

    def _sales_floor(self, client, rules, t):
        """(sales/day, name) of the slowest-selling item you give in t, capped at 'highest daily sales to
        match', or None when 'match daily sales to your items' is off or none of your items' sales are known."""
        if not rules.match_own_sales:
            return None
        rates = [(r, it.name) for _, it in t.give.pairs if (r := self.sales.daily_rate(client, it)) is not None]
        if not rates:
            return None
        rate, name = min(rates)
        if rules.match_sales_cap and rate > rules.match_sales_cap:
            return rules.match_sales_cap, "cap"
        return rate, name

    def _candidates(self, client, name, rules, items, universe, offers, own_ids, accepters, requested):
        """(traders not checked recently, note on where they came from). In order: people whose current
        Rolimons trade ad puts up items that make a trade with your offers (Live Ad Match: they're trading right
        now); people you've traded with who are due again; then owners of askable items (from the owner index)
        who hold enough of them for a trade with your offers inside your bands, in random order. Recent
        accepters go first (Accept Radar), then the owners online most recently (Active-first targeting)."""
        def fresh(u):
            return u not in own_ids and u not in rules.blocked and not self._scanned_recently(u, rules, accepters)

        ads = self._ad_matches(client, rules, items, offers, own_ids, accepters, requested)
        ad_note = f"{len(ads)} trade-ad poster(s) with a trade that fits first; " if ads else ""
        out = dict.fromkeys([*ads, *(u for u in accepters if fresh(u))])
        pool = self._owner_pool(client, rules, items, universe, offers)
        if not pool:
            return list(out), ad_note + "no item's owners could fit your offers"
        if not cloud.private():  # private mode: only the owner lists already saved on this PC are used
            self._status(name, f"Getting who owns {len(pool)} of the items you may ask for from the RoliTrade server...",
                         doing="finding")
            self.owners.sync(cloud.Cloud(), pool)
        holders = [(u, since) for u, since in self.owners.holders(pool).items() if fresh(u)]
        random.shuffle(holders)  # not most-held first: those are mostly rich collectors your user filters rule out
        radar_note, radar = "", set()
        if rules.smart_targeting:
            # Accept Radar: skip owners who've sat on everything you'd ask them for a long time, and line up
            # people who recently accepted any RoliTrade's trade first
            if rules.max_held_days:
                cutoff = time.time() - rules.max_held_days * DAY
                kept = [(u, since) for u, since in holders if not all(0 < t < cutoff for t in since.values())]
                radar_note = f", {len(holders) - len(kept)} skipped for holding their items too long"
                holders = kept
            with self._radar_lock:
                radar = self._radar[1]
            holders.sort(key=lambda h: h[0] not in radar)  # so they're among the owners the server is asked about
            radar_note += f", {sum(1 for u, _ in holders if u in radar)} recent accepters first"
        # what the server already knows about these owners: drop the ones who can't trade or fail your trader
        # filters before spending a Rolimons lookup on them, and check the ones known to pass first, the most
        # recently online ahead of the rest (someone online today sees your trade while its values still hold)
        known = self._load_shared(rules, [u for u, _ in holders[:SHARED_PREFETCH]])
        verdict = {u: self._shared_ok(rules, info) for u, info in known.items()}
        before, now = len(holders), time.time()
        holders = [h for h in holders if verdict.get(h[0]) is not False]

        def rank(h):  # the sort is stable: the shuffle holds within each group
            passes = verdict.get(h[0]) is True
            active = _idle_group(known[h[0]].get("last_online"), now) if passes else 0
            return h[0] not in radar, not passes, active

        holders.sort(key=rank)
        if known:
            radar_note += f", {before - len(holders)} skipped (no Plus or filtered out, known from the server)"
            today = sum(1 for u, _ in holders if verdict.get(u) is True
                        and _idle_group(known[u].get("last_online"), now) == 0)
            radar_note += f", {today} online in the last day first"
        deadline, fits = time.monotonic() + MATCH_SECONDS, 0
        for u, since in holders:
            if len(out) >= FRESH_CANDIDATES or time.monotonic() > deadline or self.stop_event.is_set():
                break
            if u in out:
                continue
            held = [({"ciid": None, "asset_id": a, "on_hold": False}, items[a]) for a in since]
            if engine.pick_trade(rules, offers, held, requested) is not None:
                out[u] = None
                fits += 1
        return list(out), (f"{ad_note}owners of {len(pool)} of them indexed, {len(holders)} not "
                           f"checked recently{radar_note}, {fits} hold a trade that fits")

    # ---- traders with a trade ad up ----

    def _current_ads(self):
        """{user id: their newest Rolimons trade ad} posted within AD_KEEP_SECONDS. Rolimons is read at most
        every AD_POLL_SECONDS (by whichever account asks first); each read adds the last few minutes' ads."""
        with self._ads_lock:
            now = time.time()
            if now - self._ads_at >= AD_POLL_SECONDS:
                self._ads_at = now
                self._ads.update(self.rolimons.recent_ads())
                self._ads = {u: ad for u, ad in self._ads.items() if now - ad["at"] < AD_KEEP_SECONDS}
            return dict(self._ads)

    def _ad_matches(self, client, rules, items, offers, own_ids, accepters, requested):
        """Live Ad Match: traders not checked recently whose current trade ad puts up
        items that make a trade with your offers inside your bands, of the kind the ad asks for. Newest ad first. (Item types not looked up yet pass here;
        the face and gear filters apply when the trader's inventory is read.)"""
        ads = self._current_ads()
        out = []
        for u, ad in sorted(ads.items(), key=lambda x: -x[1]["at"]):
            if u in own_ids or u in rules.blocked or self._scanned_recently(u, rules, accepters):
                continue
            up = [({"ciid": None, "asset_id": a, "on_hold": False}, items[a]) for a in ad["offer"]
                  if a in items and rules.request_reject(items[a], self._type(a)) is None]
            if up and engine.pick_trade(rules, offers, up, requested, kinds=_ad_kinds(rules, ad)) is not None:
                out.append(u)
        return out

    def _pick_for_ad(self, client, rules, offers, pairs, requested, ad):
        """A trade shaped by this trader's own trade ad: asking only for items they put up, of the kind the ad
        asks for, giving an item the ad asks for by name when you have one. None if no such trade fits."""
        up = [p for p in pairs if p[1].asset_id in ad["offer"]]
        if not up:
            return None
        kinds = _ad_kinds(rules, ad)
        named = engine.offers_giving(offers, ad["request"]) if ad["request"] else None
        for index in ([named] if named else []) + [offers]:
            t = self._pick_clean(client, rules, index, up, requested, kinds)
            if t is not None:
                t.via = "ad"
                return t
        return None

    def _owner_pool(self, client, rules, items, universe, offers):
        """Askable items whose owners are worth indexing: no bigger than any get side could use, not ruled out
        by cached sales, then the most valuable 'maximum valued items in universe' valued ones and
        'maximum unvalued items in universe' RAP-only ones."""
        ranges = [hi for rs in engine.request_worth_ranges(rules, offers).values() for _, hi in rs]
        if not ranges:
            return []
        fit = [items[a] for a in universe if items[a].worth <= max(ranges)]
        self._ensure_types(client, {it.asset_id for it in fit})  # so faces/gears are left out before owners are read
        fit = [it for it in fit if rules.request_reject(it, self._type(it.asset_id)) is None
               and not ((v := self.sales.cached(it, rules, small=True)) and v.bad)]
        floor = self._slowest_offer_rate(client, rules, offers)
        if floor:
            # an item known to sell slower than every item you could give is never asked for (unless it's a
            # small add-on, which skips the sales check), so its owners would only be false leads
            never_small = rules.small_share * max(ranges)
            fit = [it for it in fit if it.worth < never_small
                   or (rate := self.sales.cached_rate(it)) is None or rate >= floor]
        fit.sort(key=lambda it: it.worth, reverse=True)
        return ([it.asset_id for it in fit if it.valued][:rules.max_valued_universe]
                + [it.asset_id for it in fit if not it.valued][:rules.max_unvalued_universe])

    def _slowest_offer_rate(self, client, rules, offers):
        """The lowest sales/day any trade's 'match daily sales to your items' floor can be with these offers
        (the slowest-selling item you could give, capped at 'highest daily sales to match'), or None if the
        rule is off or your items' sales aren't known."""
        if not rules.match_own_sales:
            return None
        mine = {it.asset_id: it for sides, _ in offers.values() for side in sides for _, it in side.pairs}
        rates = [r for it in mine.values() if (r := self.sales.daily_rate(client, it)) is not None]
        if len(rates) < len(mine):  # one unknown item could lower the floor to anything
            return None
        floor = min(rates, default=None)
        return min(floor, rules.match_sales_cap) if floor is not None and rules.match_sales_cap else floor

    def _refresh_radar(self, rules, report=(), force=False):
        """Fetch Accept Radar's shared accepter list if it's older than RADAR_REFRESH_SECONDS (or force), reporting
        these user ids (people who just accepted one of your bot's trades) on the way. Offline keeps the old list.
        In private mode nothing is fetched or reported."""
        if cloud.private():
            return
        with self._radar_lock:
            if not (force or report) and time.time() - self._radar[0] < RADAR_REFRESH_SECONDS:
                return
            try:
                found = cloud.Cloud().accepters(report)
            except (requests.RequestException, ValueError, KeyError) as e:
                log.warning(f"Accept Radar: couldn't reach the RoliTrade server ({e.__class__.__name__}); "
                            f"using the list it had.")
                return
            self._radar = (time.time(), set(found))

    def _accepters(self, account_id, rules):
        """People this account has completed a trade with (if 'recontact accepters' is on)."""
        if not rules.recontact_accepters:
            return set()
        with self.activity.lock:
            return {s["partner_id"] for s in self.activity.data
                    if s["account_id"] == account_id and s["type"] == "completed"}

    def _scanned_recently(self, user_id, rules, accepters):
        if time.time() - self._no_fit.get(user_id, 0) < NO_FIT_SECONDS or user_id in self._sandbox_seen:
            return True
        days = rules.scanned_expiry_days
        if user_id in accepters:
            days = min(days, rules.accepter_recontact_days)
        with self.scanned.lock:
            ts = self.scanned.data.get(user_id)
        return ts is not None and time.time() - ts < days * DAY

    def _filtered_out(self, rules, info):
        """Which of your trader filters rules this trader out (short, for the cycle summary), or None if they pass."""
        if not info or info.get("terminated"):
            return "not on Rolimons"
        if rules.verified_only and "verified" not in (info.get("rolibadges") or {}):
            return "not verified"
        if rules.max_days_offline is not None:
            last = info.get("last_online")
            if not last or time.time() - last > rules.max_days_offline * DAY:
                return "offline too long"
        if rules.max_user_rap is not None and (info.get("rap") or 0) > rules.max_user_rap:
            return "RAP too high"
        return None

    def _trade_for(self, client, name, rules, items, offers, their_id, requested):
        """(trade, None, their Rolimons info) with this user, or (None, why not, None).
        Rolimons is asked first: it rules out traders who aren't Premium (about half of item owners can't trade)
        or fail your trader filters without spending Roblox calls on reading their inventory. Those, and anyone
        a trade is found for, are marked scanned ('scanned users expiry days'). Someone with no trade that fits
        right now is only passed over for NO_FIT_SECONDS: their inventory and the values change.
        A trader a trade was found for is marked by the caller, after the send."""
        info = self._player(name, their_id)
        if info is False:
            return None, None, None  # stopped while waiting on Rolimons
        why = "can't be traded with" if info and info.get("premium") is False else self._filtered_out(rules, info)
        if why is None:
            try:
                can_trade = client.can_trade_with(their_id)
                theirs = client.tradable_items(their_id) if can_trade else None
            except (VerificationRequired, RobloxBusy):  # an outage is waited out once, not once per trader
                raise
            except RobloxError as e:
                log.warning(f"Skipping user {their_id}: {e}")
                self._pass_over(their_id)  # not asked again every cycle
                return None, "couldn't be read", None
            why = None if can_trade else "can't be traded with"
        t = None
        if why is None:
            if len(theirs) < rules.min_total_items:
                why = "had too few items"
            elif not (pairs := self._askable(client, rules, items, theirs)):
                why = "had nothing you'd ask for"
            else:
                with self._ads_lock:
                    ad = self._ads.get(their_id)
                if ad and time.time() - ad["at"] < AD_KEEP_SECONDS:
                    t = self._pick_for_ad(client, rules, offers, pairs, requested, ad)
                if t is None and rules.focus_ids:
                    # focus items come before the upgrade/downgrade balance: each only fits its own kind
                    focus = engine.offers_giving(offers, rules.focus_ids)
                    t = self._pick_clean_from(client, rules, focus, pairs, requested, None) if focus else None
                sent =self.kinds_this_window(client.user_id) if rules.balance_kinds and t is None else Counter()
                for kinds in rules.kind_order(sent) if t is None else ():
                    t = self._pick_clean(client, rules, offers, pairs, requested, kinds)
                    if t is not None:
                        break
                if t is None:
                    why = "had no trade inside your bands"
            if why is not None:
                self._pass_over(their_id)
                return None, why, None
        if why:
            self._mark_scanned(their_id)
            return None, why, None
        return t, None, info  # marked scanned by the caller once the trade has really gone out

    def _mark_scanned(self, their_id):
        """Not looked at again for 'scanned users expiry days'. A sandbox run only moves on from them itself:
        who its settings rule out says nothing about the settings a later run uses."""
        if self.sandbox:
            self._sandbox_seen.add(their_id)
            return
        with self.scanned.lock:
            self.scanned.data[their_id] = time.time()

    def _pass_over(self, their_id):
        """Not looked at again for NO_FIT_SECONDS (in a sandbox run: for the rest of that run only)."""
        if self.sandbox:
            self._sandbox_seen.add(their_id)
        else:
            self._no_fit[their_id] = time.time()

    def _load_shared(self, rules, ids):
        """Ask the server for its Rolimons info on these traders (sending the lookups this bot made since last time).
        {user id: info} for the ones it knows; {} when it can't be reached or private mode is on (the bot then
        looks them up itself)."""
        if not ids or cloud.private():
            return {}
        with self._shared_lock:
            report, self._player_reports = self._player_reports, {}
        try:
            found = cloud.Cloud().players(ids, report)
        except (requests.RequestException, ValueError, KeyError) as e:
            log.info(f"Couldn't get trader info from the RoliTrade server ({e.__class__.__name__}); using Rolimons only.")
            with self._shared_lock:  # keep them for next time
                self._player_reports = dict(list({**report, **self._player_reports}.items())[:MAX_PLAYER_REPORTS])
            return {}
        found = {u: i for u, i in found.items() if _sane_shared(i)} if isinstance(found, dict) else {}
        with self._shared_lock:
            self._shared.update(found)
            if len(self._shared) > 50000:  # keep memory in check over a long run
                cutoff = time.time() - SHARED_PLAYER_SECONDS
                self._shared = {u: i for u, i in self._shared.items() if i.get("at", 0) > cutoff}
        return found

    def _shared_ok(self, rules, info):
        """True if the server's info says this trader passes your trader filters, False if not, None if it's too old."""
        if time.time() - info.get("at", 0) > SHARED_PLAYER_SECONDS:
            return None
        player = _from_shared(info)
        return bool(player) and player.get("premium") is not False and self._filtered_out(rules, player) is None

    def _player(self, name, their_id):
        """Rolimons info for a trader (None if Rolimons has none): the server's copy while it's fresh, else a lookup
        (shared with the server afterwards). While Rolimons' lookup limit is used up this waits as long as Rolimons
        asks rather than skipping the trader. False if the bot was stopped meanwhile."""
        with self._shared_lock:
            hit = self._shared.get(their_id)
        if hit and time.time() - hit.get("at", 0) < SHARED_PLAYER_SECONDS:
            return _from_shared(hit)
        while True:
            try:
                info = self.rolimons.player(their_id)
                if info and not cloud.private():  # lookups made in private mode are never shared, even later
                    with self._shared_lock:
                        if len(self._player_reports) < MAX_PLAYER_REPORTS:
                            self._player_reports[their_id] = {
                                "name": str(info.get("name") or "")[:40], "premium": info.get("premium"),
                                "terminated": bool(info.get("terminated")), "last_online": info.get("last_online"),
                                "rap": info.get("rap") or 0, "verified": "verified" in (info.get("rolibadges") or {})}
                return info
            except Busy as e:
                until = time.strftime("%H:%M:%S", time.localtime(e.until))
                self._set(name, f"Rolimons trader-info limit reached; continuing at {until}.")
                if self.stop_event.wait(max(1.0, e.until - time.time())):
                    return False

    def _askable(self, client, rules, items, instances):
        """(instance, Item) pairs of someone else's items that may be asked for. Items whose cached sales
        say no even for a small part of a trade are left out here, so the trade picker doesn't keep landing on them."""
        self._ensure_types(client, {i["asset_id"] for i in instances})
        out = []
        for inst in instances:
            item = items.get(inst["asset_id"])
            if inst["on_hold"] or rules.request_reject(item, self._type(inst["asset_id"])) is not None:
                continue
            known = self.sales.cached(item, rules, small=True)
            if known is not None and known.bad:
                continue
            out.append((inst, item))
        return out

    def _send(self, client, name, rules, their_id, their_name, t):
        """'sent', 'failed', 'stale' (failed because you no longer own an item it offered: a trade of yours
        went through since your inventory was read), or 'capped' (Roblox refused with a rate limit, usually the
        daily cap). In a sandbox run the trade is kept for the Sandbox page instead of going to Roblox ('sent')."""
        if self.sandbox:
            rec = self._record("sandbox", client, name, None, their_id, their_name, t.give.pairs, t.get.pairs,
                               (t.kind, t.gain_pct), give_robux=rules.flat_robux, via=t.via)
            self._set(name, f"Sandbox: would send {t.kind} to {rec['partner_name']}{' (matched to their trade ad)' if t.via else ''}: "
                            f"{_names(rec['give'])} for {_names(rec['get'])} ({t.gain_pct:+.1f}%)", doing="sending")
            return "sent"
        try:
            trade_id = client.send_trade(their_id, [i["ciid"] for i, _ in t.give.pairs],
                                         [i["ciid"] for i, _ in t.get.pairs], give_robux=rules.flat_robux)
        except requests.RequestException:
            # the connection dropped mid-send: Roblox may have made the trade anyway. If it's in your outbounds
            # it's recorded like any send; either way this trader isn't sent another one straight after.
            self._no_fit[their_id] = time.time()
            with self.activity.lock:
                known = {s["trade_id"] for s in self.activity.data if s["account_id"] == client.user_id}
            trade_id = next((r["id"] for r in client.trade_list("outbound")
                             if str((r.get("user") or {}).get("id")) == str(their_id) and str(r["id"]) not in known), None)
            if trade_id is None:
                raise
        except RateLimited:
            self._set(name, f"Roblox refused the send (429, usually the daily trade limit). Pausing {CAP_RETRY_SECONDS // 60} min.")
            self.stop_event.wait(CAP_RETRY_SECONDS)
            return "capped"
        except VerificationRequired:
            raise
        except RobloxError as e:
            invalid = {c for err in e.errors if err.get("code") == INVALID_ITEMS for c in err.get("fieldData") or []}
            if invalid & {i["ciid"] for i, _ in t.give.pairs}:
                log.info(f"[{name}] Send to {their_id} failed: you no longer own an item it offered. Re-reading your inventory.")
                return "stale"
            log.warning(f"[{name}] Send to {their_id} failed: {e}")
            return "failed"
        rec = self._record("sent", client, name, trade_id, their_id, their_name, t.give.pairs, t.get.pairs,
                           (t.kind, t.gain_pct), give_robux=rules.flat_robux, via=t.via)
        self._set(name, f"Sent {t.kind} to {rec['partner_name']}{' (matched to their trade ad)' if t.via else ''}: "
                        f"{_names(rec['give'])} for {_names(rec['get'])} ({t.gain_pct:+.1f}%)", doing="sending")
        return "sent"

    # ---- inbound and completed trades ----

    def _inbound_loop(self, client, name, own_ids):
        """Background work: completed-trade alerts, inbound alerts and counters, the outbound canceller."""
        last_outbound_check = last_value_check = last_sweep = 0.0
        while not self.stop_event.is_set():
            rules = engine.Rules(Settings())
            cache = _PollCache(self, client, rules)
            self.rolimons.items()
            if self._values_stale(name, "inbound"):
                continue
            if rules.anti_double:
                self._hunt(client, name, rules)
                continue
            self._hunting.pop(name, None)
            if time.time() - last_value_check >= VALUE_WATCH_SECONDS:
                self._check_values(client, name, rules, cache)
                last_value_check = time.time()
            if rules.post_ads or rules.post_routility:
                self._post_ads(client, name, rules, cache)
            self._check_completed(client, name, rules)
            open_inbounds = self._check_inbounds(client, name, rules, own_ids, cache)
            if (rules.decline_missing and open_inbounds is not None
                    and time.time() - last_sweep >= MISSING_SWEEP_SECONDS):
                self._sweep_missing(client, name, rules, cache, open_inbounds)
                last_sweep = time.time()
            if rules.cancel_enabled and time.time() - last_outbound_check >= rules.cancel_every:
                self._check_outbounds(client, name, rules, cache)
                last_outbound_check = time.time()
            self.stop_event.wait(INBOUND_POLL_SECONDS)

    def _hunt(self, client, name, rules):
        """Anti-double trade: for HUNT_RECHECK_SECONDS, read the inbound list every few seconds and judge each new
        trade from the watched username at once. The list names the sender, so nobody else's trade costs a request."""
        who = rules.anti_double_user
        state = self._hunting.get(name)
        if state is None:
            state = self._hunting[name] = {"seen": set(), "gap": HUNT_POLL_SECONDS}
            self._set(name, f"Anti-double trade is on: watching for a trade from {who} worth {rules.anti_double_min:+g}% "
                            f"or more with Robux on it. Everything else is paused.", "inbound")
        items = self.rolimons.items()  # read here, between polls, so spotting the trade costs one request
        # with 'check for NFT items' on: your copies the NFT list keeps, read here too; None = unknown, so any copy
        # of an NFT item counts
        held = None
        if rules.anti_double_nft and rules.nft:
            try:
                held = rules.held_back(client.tradable_items(client.user_id))
            except (RobloxError, requests.RequestException) as e:
                log.warning(f"[{name}] Anti-double trade: couldn't read your inventory ({e}), so a trade taking any "
                            f"copy of an NFT item is left alone for now.")
        else:
            held = set()
        until = time.time() + HUNT_RECHECK_SECONDS
        while time.time() < until and not self.stop_event.is_set():
            try:
                rows = client.trade_list("inbound", retry_429=False)
            except RateLimited:
                state["gap"] = min(30, state["gap"] * 2)
                log.info(f"[{name}] Anti-double trade: Roblox says that's too fast, now checking every {state['gap']:.1f}s.")
                self.stop_event.wait(state["gap"])
                continue
            except requests.RequestException:  # one dropped request mustn't cost the usual minute's wait
                self.stop_event.wait(state["gap"])
                continue
            for r in reversed(rows):  # oldest first
                if r["id"] not in state["seen"] and ((r.get("user") or {}).get("name") or "").lower() == who:
                    self._hunt_check(client, name, rules, r["id"], items, held)
                    state["seen"].add(r["id"])  # only once judged: a network error has it looked at again
            self._status(name, f"Anti-double trade: watching for {who}'s trade every {state['gap']:.1f}s, everything "
                               f"else paused. Last checked {time.strftime('%H:%M:%S')}.", "inbound")
            self.stop_event.wait(state["gap"])
            state["gap"] = max(HUNT_POLL_SECONDS, state["gap"] * 0.98)  # creep back to full speed after a 429

    def _hunt_check(self, client, name, rules, trade_id, items, held):
        """Accept the watched person's inbound if it's the winning half of a double trade: Robux on their side, none
        on yours, no copy your NFT list keeps (held, empty when that check is off, or None when your inventory couldn't be read: then any copy of
        an NFT item), and the gain you asked for (their Robux counted after Roblox's cut).
        Two requests from spotting it to accepting it: its details, then the accept."""
        spotted = time.time()
        for attempt in range(10):
            try:
                d = self._trade_details(client, name, trade_id, retry_429=False)
                break
            except RateLimited:  # the usual 5s+ back-off would lose the race: try again in half a second
                if attempt == 9 or self.stop_event.wait(0.5):
                    raise RobloxBusy(f"reading trade {trade_id} kept being rate limited")
        if d is None:
            return
        mine, theirs = _pairs(d["mine"]["items"], items), _pairs(d["theirs"]["items"], items)
        ev, robux = engine.evaluate(mine, theirs), d["theirs"]["robux"]
        if not robux:
            why = "it has no Robux on their side"
        elif d["mine"]["robux"]:
            why = "you'd give Robux"
        elif any(i["asset_id"] in rules.nft if held is None else i["ciid"] in held for i in d["mine"]["items"]):  # held = set() when the check is off
            why = "it asks for a copy your NFT list keeps"
        elif ev is None:
            why = "an item in it has no Rolimons value"
        else:
            gain = ev[1] + robux * ROBUX_KEPT / sum(it.worth for _, it in mine) * 100
            if gain < rules.anti_double_min:
                why = f"its gain of {gain:+.1f}% (Robux included) is under your {rules.anti_double_min:+g}% minimum"
            else:
                why = None  # no projected check here: speed is the point, and the win % is yours to set
        if why:
            self._set(name, f"Anti-double trade: left {d['partner_name']}'s inbound alone: {why}.", "inbound")
        elif self._accept(client, name, d, ev, mine, theirs, tries=4):
            log.info(f"[{name}] Anti-double trade: accepted {time.time() - spotted:.1f}s after it showed up, "
                     f"with {robux:,} Robux on it ({gain:+.1f}% counting the Robux).")
        else:
            self._set(name, f"Anti-double trade: couldn't accept {d['partner_name']}'s inbound (see the line above); "
                            f"the Robux may already be gone.", "inbound")

    def _post_ads(self, client, name, rules, cache):
        """Post this account's trade ad on each site that's switched on and due (Rolimons, RoUtility), each on its
        own timer and daily cap. The ad is built once and the same one goes to every site."""
        now = time.time()
        due = [s for s, on in (("rolimons", rules.post_ads), ("routility", rules.post_routility))
               if on and now >= self._next_ad.get((name, s), 0)]
        if not due:
            return
        acc = next((a for a in accounts.load() if a["user_id"] == client.user_id), None)
        logins = {"rolimons": accounts.roli_of(acc) if acc else None,
                  "routility": accounts.routility_of(acc) if acc else None}
        sites = []
        for s in due:
            with self.seen.lock:
                posted = [t for t in self._seen(client).get(AD_SITES[s][1], []) if now - t < DAY]
            if not logins[s]:
                self._status(name, f"Trade ads: connect {AD_SITES[s][0]} for this account on the Accounts page.", "inbound")
                self._next_ad[(name, s)] = now + 600
            elif len(posted) >= AD_SITES[s][2]:
                self._next_ad[(name, s)] = min(posted) + DAY
                self._status(name, f"Trade ads: {AD_SITES[s][2]} posted on {AD_SITES[s][0]} in the last 24 hours, next "
                                   f"at {time.strftime('%H:%M', time.localtime(self._next_ad[(name, s)]))}.", "inbound")
            else:
                sites.append((s, posted))
        if not sites:
            return
        ad = self._build_ad(client, name, rules, cache)
        if ad is None:
            for s, _ in sites:
                self._next_ad[(name, s)] = now + 600
            return
        pairs, request, how = ad
        for s, posted in sites:
            if s == "rolimons":
                result = self.rolimons.post_trade_ad(logins[s], client.user_id, [it.asset_id for _, it in pairs],
                                                     request, rules.ad_tags)
                wait = 120  # Rolimons' 15 minutes since the last ad (maybe posted elsewhere)
            else:
                result, wait = self._post_routility(client, logins[s], pairs, request, rules.ad_tags)
            site = AD_SITES[s][0]
            if result == "posted":
                with self.seen.lock:
                    self._seen(client)[AD_SITES[s][1]] = posted + [now]
                self.seen.save()
                self._next_ad[(name, s)] = now + rules.ad_minutes * 60
                asks = ", ".join([*(cache.items[a].name if a in cache.items else a for a in request), *rules.ad_tags])
                self._set(name, f"Posted a trade ad on {site}: {', '.join(it.name for _, it in pairs)} for {asks}{how}.",
                          "inbound")
            elif result == "cooldown":
                self._next_ad[(name, s)] = now + (wait or 120) + 5
            elif result == "expired":
                self._next_ad[(name, s)] = now + 3600
                self._set(name, f"Trade ads: {site} says this account's sign-in is invalid or expired. "
                                f"Connect {site} again on the Accounts page.", "inbound")
            elif result == "busy":
                self._next_ad[(name, s)] = now + 1800
                log.info(f"[{name}] Trade ads: {site} is rate limiting; trying again in 30 min.")
            else:
                self._next_ad[(name, s)] = now + 600
                log.warning(f"[{name}] {site} trade ad failed ({result}); trying again in 10 min.")

    def _build_ad(self, client, name, rules, cache):
        """(offer pairs, request asset ids, note for the log) for this account's next trade ad, or None (with a
        status saying why). Offers 'ad offer item ids' you still own plus a random item of yours per bot-picked
        slot (valued ones first), or with neither set your 4 most valuable tradable items; never copies your NFT
        list keeps or items on hold. Asks for 'ad request item ids' plus the bot-picked ones (see _auto_request)."""
        held = rules.held_back(cache.mine)
        mine = [(i, it) for i, it in _pairs(cache.mine, cache.items) if rules.offerable(i, it, held)]
        pairs = [p for p in mine if p[1].asset_id in rules.ad_offer_ids] if rules.ad_offer_ids or rules.ad_offer_auto else mine
        pairs = sorted(pairs, key=lambda p: p[1].worth, reverse=True)[:4 - rules.ad_offer_auto]
        if rules.ad_offer_auto:
            offered = {it.asset_id for _, it in pairs}
            spare = list({it.asset_id: (i, it) for i, it in mine if it.asset_id not in offered}.values())
            random.shuffle(spare)
            spare.sort(key=lambda p: not p[1].valued)  # valued items first, RAP-only ones only to fill what's left
            pairs += spare[:rules.ad_offer_auto]
        if not pairs:
            self._status(name, "Trade ads: none of the items to offer are in this inventory (or all are on hold or "
                               "kept by your NFT list or value limits).", "inbound")
            return None
        request, how = sorted(rules.ad_request_ids), ""
        if rules.ad_request_auto:
            picked = self._auto_request(client, rules, cache, pairs)
            if picked:
                request += [it.asset_id for it in picked]
                asked = sum(cache.items[a].worth for a in request if a in cache.items)
                how = f" (asks picked by the bot; asking {asked:,} for {sum(it.worth for _, it in pairs):,})"
            elif request or rules.ad_tags:
                how = " (the bot found no items to pick that pass your What to ask for filters, so it asks with just the rest)"
            else:
                self._status(name, "Trade ads: the bot found no items to ask for that pass your What to ask for filters. "
                                   "Trying again in 10 min.", "inbound")
                return None
        return pairs, request, how

    def _auto_request(self, client, rules, cache, pairs):
        """The items (rolimons.Item) for the ad's bot-picked ask slots: random valued items you'd ask for in a trade
        (every What to ask for filter: NFR list, projected, faces/gears, rares, trend, demand, item minimums, and the
        sales checks), never one offered or already asked for, that with the items you chose add up to about what
        the ad offers (AUTO_PICK_BAND; your gain bands and item counts play no part). A fresh pick each ad; the
        closest of AUTO_PICK_TRIES when none lands in the band. [] if there are no such items."""
        skip = {it.asset_id for _, it in pairs} | rules.ad_request_ids
        offer = sum(it.worth for _, it in pairs)
        target = offer - sum(cache.items[a].worth for a in rules.ad_request_ids if a in cache.items)
        if target <= 0:
            return []
        pool = [it for aid, it in cache.items.items() if it.valued and it.value <= 1.2 * target and aid not in skip]
        self._ensure_types(client, {it.asset_id for it in pool})  # faces and gears are left out before picking
        pool = [it for it in pool if rules.request_reject(it, self._type(it.asset_id)) is None
                and not ((v := self.sales.cached(it, rules)) and v.bad)]
        for _ in range(3):  # picks whose sales turn out bad are dropped and picked again
            picks = self._pick_near(pool, min(rules.ad_request_auto, len(pool)), target, offer)
            bad = [it for it in picks if self.sales.check(client, it, rules, False).bad]
            if not bad:
                return picks
            pool = [it for it in pool if it not in bad]
        return [it for it in picks if it not in bad]

    @staticmethod
    def _pick_near(pool, n, target, offer):
        """n random items from pool whose values add up to about target (see _auto_request)."""
        best = (0, [])
        for attempt in range(AUTO_PICK_TRIES if n else 0):
            picks, left = [], target
            for k in range(n, 0, -1):  # split what's left unevenly, so the items differ in size
                share = left / k * (random.uniform(0.5, 1.5) if k > 1 else 1)
                free = [it for it in pool if it not in picks]
                near = [it for it in free if 0.8 * share <= it.value <= 1.2 * share]
                picks.append(random.choice(near) if near else min(free, key=lambda it: abs(it.value - share)))
                left -= picks[-1].value
            if not attempt or abs(left) < abs(best[0]):
                best = (left, picks)
            if AUTO_PICK_BAND[0] * offer <= offer - left <= AUTO_PICK_BAND[1] * offer:
                break
        return best[1]

    def _post_routility(self, client, login, pairs, request, tags):
        """Post the ad on RoUtility, then take down the ads the bot posted there before (RoUtility ads stay up until
        deleted; ads you posted yourself are never touched). (result, seconds to wait) as in RoUtility.post_ad."""
        rt = RoUtility(login)
        offer = [it.asset_id for _, it in pairs]
        with self.seen.lock:
            old = list(self._seen(client).get("routility_ad_ids", []))
        result, value = rt.post_ad(offer, request, tags)
        if result.startswith("failed") and old:
            # maybe RoUtility limits how many ads are up at once: make room and try once more
            old = [a for a in old if not rt.delete_ad(a)]
            result, value = rt.post_ad(offer, request, tags)
        if result != "posted":
            return result, value if result == "cooldown" else None
        ad_id = value
        if ad_id is None:  # the answer didn't say: the newest of this sign-in's ads that offers exactly these items
            mine = (rt.mine() or {}).get("ads") or []
            same = [a for a in mine if isinstance(a, dict) and sorted(str(i.get("asset_id")) for i in a.get("offering", [])
                                                                     if isinstance(i, dict)) == sorted(offer)]
            ad_id = max(same, key=lambda a: a.get("created_at") or 0).get("id") if same else None
        old = [a for a in old if a != ad_id and not rt.delete_ad(a)]  # ones that couldn't be deleted are tried next time
        with self.seen.lock:
            self._seen(client)["routility_ad_ids"] = old + ([ad_id] if ad_id else [])
        self.seen.save()
        return "posted", None

    def _check_values(self, client, name, rules, cache):
        """Log (and post to Discord) Rolimons value changes and projected flags on this account's items since the
        last check. Items with a custom value are skipped: their value is yours."""
        now = {}
        for inst in cache.mine:
            item = cache.items.get(inst["asset_id"])
            if item is not None and not item.custom:
                now[item.asset_id] = (item.value, item.projected, item.name)
        with self.values.lock:
            before = self.values.data.get(str(client.user_id))
            self.values.data[str(client.user_id)] = {a: [v, p] for a, (v, p, _) in now.items()}
        self.values.save()
        if before is None:  # first check for this account: nothing to compare with yet
            return
        changes = []
        for aid, (value, projected, item_name) in now.items():
            if aid not in before:
                continue
            old_value, old_projected = before[aid]
            if old_value != value:
                old_s = "RAP-only" if old_value <= 0 else f"{old_value:,}"
                new_s = "RAP-only" if value <= 0 else f"{value:,}"
                pct = f" ({(value - old_value) / old_value:+.1%})" if old_value > 0 and value > 0 else ""
                changes.append(f"{'📈' if value > old_value else '📉'} {item_name}: value {old_s} → {new_s}{pct}")
            if projected != old_projected:
                changes.append(f"⚠️ {item_name} is now marked projected" if projected
                               else f"✅ {item_name} is no longer marked projected")
        for line in changes:
            self._set(name, line, "inbound")
        if changes and rules.webhook and rules.notify_values:
            try:
                text = f"**{name}**: your items changed on Rolimons\n" + "\n".join(changes)
                requests.post(rules.webhook, json={"content": text[:1900]}, timeout=15)
            except requests.RequestException as e:
                log.warning(f"Discord webhook failed ({e.__class__.__name__}).")  # the message can contain the webhook URL

    def recheck_inbounds(self):
        """Forget which inbounds were already handled or alerted, so all open ones get checked again."""
        with self.seen.lock:
            for acct in self.seen.data.values():
                acct["inbound"] = []
                acct.pop("notified", None)
                acct.pop("checked", None)
        self.seen.save()
        return "Open inbounds will be checked again on the next poll (within a minute while the bot runs)."

    def _seen(self, client):
        return self.seen.data.setdefault(str(client.user_id), {})

    def _check_completed(self, client, name, rules):
        rows = client.trade_list("completed")
        with self.seen.lock:
            acct = self._seen(client)
            known = acct.get("completed")
            # first ever check: remember what's already there instead of alerting on old history
            had = set(known or ())
            new = [] if known is None else [r for r in rows if r["id"] not in had]
            if known is None:
                acct["completed"] = [r["id"] for r in rows][:500]
        if known is None:
            self.seen.save()
        if not new:
            return
        items = self.rolimons.items()
        with self.activity.lock:
            ours = {s["trade_id"] for s in self.activity.data if s["account_id"] == client.user_id and s["type"] in SENDS}
        accepted = []  # people who accepted a trade this bot sent (or countered with), for Accept Radar
        for r in reversed(new):
            d = self._trade_details(client, name, r["id"])
            if d is None:
                self._mark(client, "completed", r["id"])
                continue
            mine, theirs = _pairs(d["mine"]["items"], items), _pairs(d["theirs"]["items"], items)
            rec = self._record("completed", client, name, d["id"], d["partner_id"], d["partner_name"], mine, theirs,
                               engine.evaluate(mine, theirs), d["mine"]["robux"], d["theirs"]["robux"])
            self._set(name, f"Trade completed with {rec['partner_name']}: gave {_names(rec['give'])}, got {_names(rec['get'])}.", "inbound")
            if rules.webhook and rules.notify_completed:
                _notify(rules.webhook, "Trade accepted", 0x18794E, rec)
            if rec["trade_id"] in ours:
                accepted.append(rec["partner_id"])
            # marked known only once it's recorded: a timeout above means it's picked up again on the next poll
            self._mark(client, "completed", r["id"])
        if new:
            cloudsync.push_history(self.activity)
        if accepted and rules.smart_targeting:
            self._refresh_radar(rules, report=accepted)

    def _check_inbounds(self, client, name, rules, own_ids, cache):
        """Alerts, auto-accepts, counters and missing-item declines for new inbounds. Returns the open inbounds."""
        rows = client.trade_list("inbound", pages=5)
        open_ids = {r["id"] for r in rows}  # details of inbounds no longer open are dropped (Auto Sweep on or off)
        self._inbound_details[name] = {i: d for i, d in self._inbound_details.get(name, {}).items() if i in open_ids}
        with self.seen.lock:
            acct = self._seen(client)
            first_run = acct.get("inbound") is None
            if first_run:  # inbounds already open before RoliTrade ever ran here are yours to answer
                acct["inbound"] = [r["id"] for r in rows][:1000]
            handled, notified = set(acct.get("inbound", [])), set(acct.get("notified", []))
            checked = set(acct.get("checked", []))  # alert already decided, only the counter is pending
        if first_run:
            self.seen.save()
            if rows:
                self._set(name, f"{len(rows)} inbound(s) were already open before RoliTrade first ran on this account: "
                                f"left for you. 'Recheck inbounds' on the Dashboard has the bot go through them.", "inbound")
        todo = [r for r in reversed(rows) if r["id"] not in handled]  # oldest first
        text = f"Watching inbounds: {len(rows)} open, {len(todo)} new. Counters {'on' if rules.counter else 'off'}."
        if todo or time.time() - self._inbound_logged.get(name, 0) >= INBOUND_LOG_SECONDS:
            self._set(name, text, "inbound")  # log only news, or an unchanged watch every 10 minutes
            self._inbound_logged[name] = time.time()
        else:
            self._status(name, f"{text} Last checked {time.strftime('%H:%M:%S')}.", "inbound")
        # set once Roblox refuses a counter (429); counters then wait an hour, inbounds still get their alert check
        capped = time.time() < self._counter_retry_at.get(name, 0)
        waiting = 0
        for r in todo:
            if self.stop_event.is_set():
                return
            if capped and r["id"] in checked:
                waiting += 1
                continue
            d = self._trade_details(client, name, r["id"])
            if d is None:
                continue  # looked at again on the next poll, if it's still open
            if str(d["partner_id"]) in own_ids or str(d["partner_id"]) in rules.blocked:
                log.info(f"[{name}] Leaving {d['partner_name']}'s inbound alone: "
                         f"{'your own account' if str(d['partner_id']) in own_ids else 'on your blocked list'}.")
                self._mark(client, "inbound", d["id"])
                continue
            self._inbound_details.setdefault(name, {})[d["id"]] = d
            mine, theirs = _pairs(d["mine"]["items"], cache.items), _pairs(d["theirs"]["items"], cache.items)
            ev = engine.evaluate(mine, theirs)
            cleanup = rules.decline_missing
            missing = self._missing_mine(d, cache) if cleanup else None
            good, notes, their_now = False, [], None
            if missing is None and ev is not None and rules.is_good(*ev):
                good, notes, their_now, missing = self._vet_inbound(client, name, rules, d, theirs, cache)
            if missing and cleanup:
                if self._decline_inbound(client, name, d, cache, missing):
                    self._mark(client, "inbound", d["id"])
                    continue
            # with auto-accept on, why this one is left for you (None = it will be accepted)
            held_back = self._accept_block(client, name, rules, d, ev, theirs, notes, cache) if good and rules.auto_accept else None
            if good and d["id"] not in notified:
                rec = self._record("good_inbound", client, name, d["id"], d["partner_id"], d["partner_name"],
                                   mine, theirs, ev, d["mine"]["robux"], d["theirs"]["robux"], notes, review=held_back)
                self._set(name, f"Good inbound from {rec['partner_name']}: {ev[0]} {ev[1]:+.1f}%"
                                f"{' (possibly inflated item)' if notes else ''}"
                                f"{f'. Not auto-accepted: {held_back}' if held_back else ''}.", "inbound")
                if rules.webhook and rules.notify_good_inbound:
                    _notify(rules.webhook, "Good inbound", 0x2563EB, rec, ping=rules.ping_good_inbound)
                self._mark(client, "notified", d["id"])
            if good and rules.auto_accept and not held_back and self._accept(client, name, d, ev, mine, theirs):
                self._mark(client, "inbound", d["id"])
                continue
            countered = None if capped else self._maybe_counter(client, name, rules, d, good, ev, cache, their_now)
            if capped or countered == "capped":
                if not capped:
                    self._counter_retry_at[name] = time.time() + CAP_RETRY_SECONDS
                capped = True  # left unhandled so the counter is retried once Roblox allows it again
                waiting += 1
                if d["id"] not in checked:
                    self._mark(client, "checked", d["id"])
                continue
            # Auto-decline: a clearly bad inbound the bot made no counter for. Never a good one, one carrying
            # their Robux (the gain doesn't count it), or one with an item Rolimons doesn't list.
            if (countered is None and not good and ev is not None and not d["theirs"]["robux"]
                    and rules.declines(*ev)):
                self._decline_inbound(client, name, d, cache, f"{ev[0]} {ev[1]:+.1f}% is below your "
                                                              f"{rules.decline_below:+g}% auto-decline line")
            self._mark(client, "inbound", d["id"])
        if capped:
            self._status(name, f"{text} Roblox trade limit hit: {waiting} inbound(s) checked, counters retry at "
                                f"{time.strftime('%H:%M', time.localtime(self._counter_retry_at[name]))}.", "inbound")
        return rows

    def _missing_mine(self, d, cache):
        """'you no longer own X, Y' if an item an inbound asks you for has left your inventory, else None.
        Never when your inventory came back empty (a bad read, not a real loss)."""
        held = {i["ciid"] for i in cache.mine}
        gone = [i["name"] for i in d["mine"]["items"] if i["ciid"] not in held]
        return f"you no longer own {', '.join(gone)}" if gone and held else None

    def _decline_inbound(self, client, name, d, cache, reason):
        """Decline an inbound (one that can't go through because an item has gone, or a bad one under Auto-decline).
        True if declined."""
        who = d["partner_name"]
        try:
            client.decline_trade(d["id"])
        except VerificationRequired:
            raise
        except RobloxError as e:
            log.warning(f"[{name}] Couldn't decline {who}'s inbound: {e}")
            return False
        self._inbound_details.get(name, {}).pop(d["id"], None)
        mine, theirs = _pairs(d["mine"]["items"], cache.items), _pairs(d["theirs"]["items"], cache.items)
        self._record("declined", client, name, d["id"], d["partner_id"], who, mine, theirs, engine.evaluate(mine, theirs),
                     d["mine"]["robux"], d["theirs"]["robux"], [reason])
        self._set(name, f"Declined {who}'s inbound: {reason}.", "inbound")
        return True

    def _sweep_missing(self, client, name, rules, cache, rows):
        """Decline open inbounds asking for an item you've since traded away or sold. Each trade's details are
        read once (a trade never changes) and kept while it's open."""
        open_ids = {r["id"] for r in rows}
        known = self._inbound_details[name] = {i: d for i, d in self._inbound_details.get(name, {}).items() if i in open_ids}
        declined = 0
        for r in rows:
            if self.stop_event.is_set():
                return
            d = known.get(r["id"])
            if d is None:
                d = self._trade_details(client, name, r["id"])
                if d is None:
                    continue
                known[r["id"]] = d
            missing = self._missing_mine(d, cache)
            if missing and self._decline_inbound(client, name, d, cache, missing):
                declined += 1
                self.stop_event.wait(rules.cancel_cooldown)
        if declined:
            log.info(f"[{name}] Declined {declined} inbound(s) asking for items you no longer own.")

    def _vet_inbound(self, client, name, rules, d, theirs, cache):
        """Is an inbound inside the good bands really good? Not if an item no longer belongs to the side
        offering it, or anything you'd receive is projected. Possibly-inflated items stay good but get a note.
        Returns (good, notes, their current tradable items or None, why it can't go through or None)."""
        who = d["partner_name"]
        held = {i["ciid"] for i in cache.mine}
        gone = [i["name"] for i in d["mine"]["items"] if i["ciid"] not in held]
        if gone:
            log.info(f"[{name}] Ignoring inbound from {who}: you no longer own {', '.join(gone)}.")
            return False, [], None, None  # (with declining on, _missing_mine caught this already)
        try:
            their_now = client.tradable_items(d["partner_id"])
        except (VerificationRequired, RobloxBusy):  # an outage: the inbound stays unhandled and is judged again later
            raise
        except RobloxError as e:
            log.warning(f"[{name}] Ignoring inbound from {who}: couldn't check they still own their items ({e}).")
            return False, [], None, None
        held = {i["ciid"] for i in their_now}
        gone = [i["name"] for i in d["theirs"]["items"] if i["ciid"] not in held]
        if gone:
            log.info(f"[{name}] Ignoring inbound from {who}: they no longer own {', '.join(gone)}.")
            # an empty inventory is more likely hidden than emptied, so that never counts as gone
            return False, [], their_now, (f"they no longer own {', '.join(gone)}" if held else None)
        notes = []
        for _, it in theirs:
            v = self.sales.check(client, it, rules)
            if v.projected:
                log.info(f"[{name}] Ignoring inbound from {who}: {it.name} looks projected ({v.projected}).")
                return False, [], their_now, None
            if v.inflated:
                notes.append(f"{it.name}: {v.inflated}")
        return True, notes, their_now, None

    def _accept_block(self, client, name, rules, d, ev, theirs, notes, cache):
        """Why auto-accept leaves this good inbound (already vetted: both sides still own their items, nothing
        projected) for you to decide, or None if it clears the accept bands and the stricter checks."""
        lo, hi = rules.accept_bands[ev[0]]
        if not rules.is_acceptable(*ev):
            return (f"{ev[1]:+.1f}% is outside your auto-accept range for {ev[0]}s "
                    f"({lo:+g}% {'and up' if hi == math.inf else f'to {hi:+g}%'})")
        if d["mine"]["robux"]:
            why = "you'd give Robux"
        elif rules.held_back(cache.mine) & {i["ciid"] for i in d["mine"]["items"]}:
            why = "it asks for a copy your NFT list keeps"
        elif any(it is not None and rules.kept_by_worth(it) for _, it in _pairs(d["mine"]["items"], cache.items)):
            why = "it asks for an item your 'never offer' value limits keep"
        elif any(it is not None and self._held_rising(rules, it) for _, it in _pairs(d["mine"]["items"], cache.items)):
            why = "it asks for an item of yours that looks set to rise"
        elif notes:
            why = "an item you'd get may be inflated"
        else:
            why = next((f"{it.name}: {v.reason}" for _, it in theirs
                        if (v := self.sales.check(client, it, rules)).bad), None)
            if not why:
                why = next((f"{it.name}'s recent sales couldn't be checked" for _, it in theirs if self.sales.unknown(it)), None)
        if not why:
            cutoff = time.time() - DAY
            with self.activity.lock:
                today = sum(1 for s in self.activity.data
                            if s["type"] == "auto_accept" and s["account_id"] == client.user_id and s["ts"] > cutoff)
            if today >= rules.max_accepts_per_day:
                why = f"already auto-accepted {today} in the last 24 hours (your limit)"
        if why:
            log.info(f"[{name}] Not auto-accepting {d['partner_name']}'s inbound: {why}.")
        return why

    def _accept(self, client, name, d, ev, mine, theirs, tries=1):
        """Accept an inbound that passed its checks. True if accepted. tries > 1: a rate limit or server error is
        tried again half a second later (anti-double trade, where a second try is worth more than giving up)."""
        who = d["partner_name"]
        for left in range(tries - 1, -1, -1):
            try:
                client.accept_trade(d["id"])
                break
            except VerificationRequired:
                raise
            except RobloxError as e:
                if left and (isinstance(e, RateLimited) or (e.status or 0) >= 500) and not self.stop_event.wait(0.5):
                    continue
                log.warning(f"[{name}] Auto-accepting {who}'s inbound failed: {e}")
                return False
        self._record("auto_accept", client, name, d["id"], d["partner_id"], who, mine, theirs, ev,
                     d["mine"]["robux"], d["theirs"]["robux"])
        self._set(name, f"Auto-accepted {who}'s inbound: {ev[0]} {ev[1]:+.1f}%.", "inbound")
        return True

    def _maybe_counter(self, client, name, rules, d, good, ev, cache, their_now):
        """Counter one inbound if the settings allow. Returns 'countered', 'capped' when Roblox refused it with a
        rate limit, or None when no counter was made.
        Counters don't count toward the bot's own daily cap, only trades sent from scratch do."""
        who = d["partner_name"]
        if not rules.counter or (good and rules.dont_counter_wins):
            return None
        if (d["mine"]["robux"] or d["theirs"]["robux"]) and not rules.counter_robux_inbounds:
            log.info(f"[{name}] Not countering {who}: the inbound has Robux.")
            return None
        if ev is not None and ev[1] > rules.good_bands[ev[0]][1]:
            log.info(f"[{name}] Not countering {who}: {ev[0]} {ev[1]:+.1f}% is above your good-inbound range, "
                     f"so it's left for you to look at.")
            return None
        # a counter is our own fresh offer: their Robux is never carried over, only items
        their_id = d["partner_id"]
        # counted from the activity record, so the limit survives restarts and network retries
        now = time.time()
        cutoff = now - (rules.counter_reset_hours * 3600 if rules.counter_reset_hours > 0 else 30 * DAY)
        with self.activity.lock:
            mine = [s["ts"] for s in self.activity.data if s["type"] == "counter" and s["account_id"] == client.user_id
                    and str(s["partner_id"]) == str(their_id) and s["ts"] > cutoff]
        if rules.max_counters_per_user and len(mine) >= rules.max_counters_per_user:
            log.info(f"[{name}] Not countering {who}: already countered {rules.max_counters_per_user} time(s).")
            return None
        if mine and now - max(mine) < COUNTER_GAP_SECONDS:
            log.info(f"[{name}] Not countering {who}: countered them {int((now - max(mine)) // 60)} min ago.")
            return None
        if not cache.offers:
            log.info(f"[{name}] Not countering {who}: nothing of yours can be offered.")
            return None
        try:
            their_now = client.tradable_items(their_id) if their_now is None else their_now
        except VerificationRequired:
            raise
        except RobloxError as e:
            log.warning(f"[{name}] Couldn't read {who}'s inventory to counter: {e}")
            return None
        pairs = self._askable(client, rules, cache.items, their_now)
        t = self._pick_clean(client, rules, cache.offers, pairs, Counter())
        if t is None:
            log.info(f"[{name}] No counter for {who} fits your Trade rules bands.")
            return None
        try:
            trade_id = client.counter_trade(d["id"], their_id, [i["ciid"] for i, _ in t.give.pairs],
                                            [i["ciid"] for i, _ in t.get.pairs], give_robux=rules.flat_robux)
        except RateLimited:
            self._set(name, f"Roblox refused the counter (429, usually the daily trade limit). "
                            f"Pausing counters {CAP_RETRY_SECONDS // 60} min.", "inbound")
            return "capped"
        except VerificationRequired:
            raise
        except RobloxError as e:
            log.warning(f"[{name}] Counter to {who} failed: {e}")
            return None
        rec = self._record("counter", client, name, trade_id, their_id, who, t.give.pairs, t.get.pairs,
                           (t.kind, t.gain_pct), give_robux=rules.flat_robux)
        self._set(name, f"Countered {who}: {_names(rec['give'])} for {_names(rec['get'])} ({t.gain_pct:+.1f}%)", "inbound")
        return "countered"

    def _check_outbounds(self, client, name, rules, cache):
        """Cancel open outbounds you no longer own items for, whose gain has drifted below the cancel floor,
        or that ask for an item that has turned projected since."""
        rows = client.trade_list("outbound", pages=10)
        with self.activity.lock:  # the kind each trade was sent as: its cancel floor is that kind's, whatever values did since
            sent_as = {s["trade_id"]: s.get("kind") for s in self.activity.data
                       if s["account_id"] == client.user_id and s["type"] in SENDS}
        if rules.cancel_only_bot:
            rows = [r for r in rows if str(r["id"]) in sent_as]
        # a trade never changes, so each one's details are read once and kept while it's open
        open_ids = {r["id"] for r in rows}
        known = self._outbound_details[name] = {i: d for i, d in self._outbound_details.get(name, {}).items()
                                                if i in open_ids}
        # read now, not from the start of this poll: an item received minutes ago may already be in an outbound
        held = {i["ciid"] for i in client.tradable_items(client.user_id)}
        cancelled = 0
        for r in rows:
            if self.stop_event.is_set():
                return
            d = known.get(r["id"])
            if d is None:
                d = self._trade_details(client, name, r["id"])
                if d is None:
                    continue
                known[r["id"]] = d
            mine, theirs = _pairs(d["mine"]["items"], cache.items), _pairs(d["theirs"]["items"], cache.items)
            ev = engine.evaluate(mine, theirs)
            reason = None
            gone = [i["name"] for i in d["mine"]["items"] if i["ciid"] not in held]
            if rules.cancel_not_owned and gone and held:  # an empty inventory is a bad read, not everything gone
                reason = f"you no longer own {', '.join(gone)}"
            elif ev is not None:
                rap_sum = sum(it.rap for _, it in mine + theirs)
                kind = sent_as.get(str(d["id"])) or ev[0]
                floor = rules.cancel_floor(kind, rap_sum)
                if ev[1] < floor:
                    reason = f"{kind} drifted to {ev[1]:+.1f}%, below the {floor:+.1f}% cancel floor"
            if reason is None and rules.cancel_projected:
                get_worth = sum(it.worth for _, it in theirs if it)
                for _, it in theirs:  # judged as when sending: a small add-on gets the lenient listing bar
                    if it and (why := self.sales.check(client, it, rules, it.worth < rules.small_share * get_worth).projected):
                        reason = f"{it.name} now looks projected ({why})"
                        break
            if reason is None:
                continue
            try:
                client.decline_trade(d["id"])
            except VerificationRequired:
                raise
            except RobloxError as e:
                log.warning(f"[{name}] Couldn't cancel outbound to {d['partner_name']}: {e}")
                continue
            cancelled += 1
            known.pop(r["id"], None)
            self._record("cancelled", client, name, d["id"], d["partner_id"], d["partner_name"], mine, theirs, ev,
                         d["mine"]["robux"], d["theirs"]["robux"], [reason])
            self._set(name, f"Cancelled outbound to {d['partner_name']}: {reason}.", "inbound")
            self.stop_event.wait(rules.cancel_cooldown)
        log.info(f"[{name}] Checked {len(rows)} open outbound(s); cancelled {cancelled}.")

    def _mark(self, client, key, trade_id):
        with self.seen.lock:
            acct = self._seen(client)
            acct[key] = ([trade_id] + [i for i in acct.get(key, []) if i != trade_id])[:1000]
        self.seen.save()

    # ---- shared ----

    def _record(self, typ, client, name, trade_id, their_id, their_name, give_pairs, get_pairs, ev,
                give_robux=0, get_robux=0, notes=(), via="", review=None):
        rec = {
            **({"via": via} if via else {}),  # "ad" = a send matched to the trader's own trade ad
            **({"review": review} if review else {}),  # why auto-accept left a good inbound for you
            "notes": list(notes),
            "ts": time.time(), "type": typ, "account_id": client.user_id, "account": name,
            "trade_id": str(trade_id), "partner_id": str(their_id), "partner_name": their_name or str(their_id),
            "kind": ev[0] if ev else None, "gain_pct": round(ev[1], 2) if ev else None,
            "give": _side(give_pairs), "get": _side(get_pairs),
            "give_worth": sum(i.worth for _, i in give_pairs if i), "get_worth": sum(i.worth for _, i in get_pairs if i),
            "give_robux": give_robux, "get_robux": get_robux,
        }
        if typ == "sandbox":  # a would-be send: for the Sandbox page only, never part of your history
            self.sandbox_trades.append(rec)
            return rec
        with self.activity.lock:
            self.activity.data.append(rec)
            others = [r for r in self.activity.data if r["type"] != "completed"]
            if len(others) > ACTIVITY_KEEP:  # completed trades are your trade history: never dropped
                drop = {id(r) for r in others[:len(others) - ACTIVITY_KEEP]}
                self.activity.data = [r for r in self.activity.data if id(r) not in drop]
            self.activity.save()
        return rec

    def _type(self, asset_id):
        with self.types.lock:
            return self.types.data.get(asset_id)

    def _ensure_types(self, client, asset_ids):
        """Look up and cache the asset type (face, gear, ...) of any of these not known yet."""
        with self.types.lock:
            missing = [a for a in asset_ids if a not in self.types.data and a != "None"]
        if not missing:
            return
        try:
            found = client.asset_types(missing)
        except RobloxError as e:
            log.warning(f"Couldn't look up item types (face/gear filters may miss some): {e}")
            return
        with self.types.lock:
            self.types.data.update(found)  # only real answers; a failed lookup is retried next time
        self.types.save()


class _PollCache:
    """What one inbound poll needs, fetched at most once: market values, your inventory, your offer index."""

    def __init__(self, bot, client, rules):
        self.bot, self.client, self.rules = bot, client, rules
        self._items = self._mine = self._offers = None

    @property
    def items(self):
        if self._items is None:
            self._items = self.bot.rolimons.items()
        return self._items

    @property
    def mine(self):
        if self._mine is None:
            self._mine = self.client.tradable_items(self.client.user_id)
        return self._mine

    @property
    def offers(self):
        if self._offers is None:
            self._offers, _ = self.bot._offers(self.client, self.rules, self.items, self.mine)
        return self._offers


def _from_shared(info):
    """The server's trader info in the shape Rolimons answers with (None when Rolimons has no data on them)."""
    if info.get("unknown"):
        return None
    return {"name": info.get("name"), "premium": info.get("premium"), "terminated": info.get("terminated"),
            "last_online": info.get("last_online"), "rap": info.get("rap"),
            "rolibadges": {"verified": 1} if info.get("verified") else {}}


def _ad_kinds(rules, ad):
    """The trade kinds a trade ad asks for, seen from your side (their upgrade is your downgrade), or None when
    the ad doesn't say, asks for both, or asks for one your trade mode leaves out (any kind may be tried then)."""
    mine = {"upgrade": "downgrade", "downgrade": "upgrade"}
    kinds = tuple(mine[tag] for tag in mine if tag in ad["tags"] and mine[tag] in rules.kinds)
    return kinds if len(kinds) == 1 else None


def _sane_shared(info):
    """Whether trader info from the server has usable numbers (anyone can report to the server)."""
    def ok(x, top):
        return x is None or (isinstance(x, (int, float)) and not isinstance(x, bool) and 0 <= x <= top)
    soon = time.time() + DAY
    return (isinstance(info, dict) and ok(info.get("last_online"), soon) and ok(info.get("rap"), 1e13)
            and ok(info.get("at"), soon))


def _idle_group(last_online, now):
    """0 if the trader was online within ACTIVE_DAYS[0] days, 1 within ACTIVE_DAYS[1], else 2."""
    idle = (now - last_online) / DAY if last_online else float("inf")
    return sum(idle > days for days in ACTIVE_DAYS)


def _pairs(instances, items):
    return [(i, items.get(i["asset_id"])) for i in instances]


def _side(pairs):
    return [{"name": it.name if it else inst["name"], "asset_id": inst["asset_id"],
             "worth": it.worth if it else None, "rap": it.rap if it else None,
             "value": it.value if it and it.valued else None} for inst, it in pairs]


def _summary(stats):
    """'12 had no trade inside your bands, 3 can't be traded with, ...' (most common first)."""
    return ", ".join(f"{n} {why}" for why, n in stats.most_common()) or "nothing yet"


def _names(side):
    return ", ".join(x["name"] or "?" for x in side) or "nothing"


def _notify(url, title, color, rec, ping=False):
    def side(items, robux):
        lines = [f"{x['name']} ({x['worth']:,})" if x["worth"] is not None else f"{x['name']} (no value)" for x in items]
        if robux:
            lines.append(f"R$ {robux:,}")
        return "\n".join(lines) or "-"
    gain = f" - {rec['kind']} {rec['gain_pct']:+.1f}%" if rec["gain_pct"] is not None else ""
    embed = {
        "title": f"{title}{gain}",
        "color": color,
        "url": f"https://www.roblox.com/users/{rec['partner_id']}/profile",
        "description": f"With **{rec['partner_name']}**",
        "fields": [
            {"name": f"You give ({rec['give_worth']:,})", "value": side(rec["give"], rec["give_robux"]), "inline": True},
            {"name": f"You get ({rec['get_worth']:,})", "value": side(rec["get"], rec["get_robux"]), "inline": True},
        ] + ([{"name": "⚠️ Possibly inflated", "value": "\n".join(rec["notes"])[:1024]}] if rec.get("notes") else [])
          + ([{"name": "Not auto-accepted", "value": rec["review"][:1024]}] if rec.get("review") else []),
        "footer": {"text": f"{rec['account']} - trade {rec['trade_id']}"},
    }
    payload = {"embeds": [embed]}
    if ping:
        payload.update(content="@everyone", allowed_mentions={"parse": ["everyone"]})
    files = None
    try:
        files = {"files[0]": ("trade.png", tradecard.render(rec), "image/png")}
        embed["image"] = {"url": "attachment://trade.png"}
    except Exception as e:  # the text embed still goes out without the picture
        log.warning(f"Couldn't draw the trade image: {e}")
    try:
        if files:
            requests.post(url, data={"payload_json": json.dumps(payload)}, files=files, timeout=30)
        else:
            requests.post(url, json=payload, timeout=15)
    except requests.RequestException as e:
        log.warning(f"Discord webhook failed ({e.__class__.__name__}).")  # the message can contain the webhook URL
