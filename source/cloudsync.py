"""Your settings and trade history, backed up on the RoliTrade server for this PC (see cloud.py).

Settings: every saved change is uploaded a few seconds later (the Discord webhook is left out, as in an export),
together with your custom values. "Restore from cloud" on the
Settings page puts the last backup back.

Trade history: completed trades are uploaded as they happen, and when RoliTrade starts it pulls any stored on the
server that this PC doesn't have (after a reinstall, say), so the Stats page keeps your whole history.
Nothing here ever stops trading: when the server can't be reached, the next save or start tries again.
In private mode (Settings → Privacy) nothing is uploaded or downloaded."""
import json
import logging
import os
import threading
import time

import requests

import cloud
import config
import engine
from config import DATA_DIR

STATE_PATH = os.path.join(DATA_DIR, "cloud_sync.json")  # {config_at, config_error, history_pushed, history_seq}
PUSH_DELAY_SECONDS = 5   # a burst of saves (Settings, custom values) becomes one upload
HISTORY_CHUNK = 200      # completed trades per upload (the server takes up to 200)

log = logging.getLogger("tradebot")
_lock = threading.RLock()     # guards the state file (never held across a request, so the Settings page never waits)
_history_lock = threading.Lock()  # one history upload or download at a time
_timer = None


def state():
    with _lock:
        try:
            with open(STATE_PATH, encoding="utf8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}


def _update(**changes):
    with _lock:
        st = {**state(), **changes}
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp = STATE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf8") as f:
            json.dump(st, f)
        os.replace(tmp, STATE_PATH)


# ---- settings ----

def backup_soon(rolimons):
    """Upload the settings PUSH_DELAY_SECONDS from now (restarting the wait if called again meanwhile)."""
    global _timer
    if cloud.private():
        return
    with _lock:
        if _timer is not None:
            _timer.cancel()
        _timer = threading.Timer(PUSH_DELAY_SECONDS, backup_now, args=(rolimons,))
        _timer.daemon = True
        _timer.start()


def backup_now(rolimons):
    """Upload the settings and custom values. Returns an error message, or None when backed up."""
    if cloud.private():
        return "private mode is on (Settings → Privacy), so nothing is sent to the RoliTrade server"
    body = json.dumps({"config": config.export_text(), "custom_values": rolimons.custom_values()})
    try:
        at = cloud.Cloud().save_config(body)
    except (requests.RequestException, ValueError, KeyError):
        why = "couldn't reach the RoliTrade server"
        _update(config_error=why)
        log.warning(f"Settings backup: {why}. It's tried again on your next save.")
        return why
    _update(config_at=at, config_error=None)
    return None


def restore(rolimons):
    """Replace your settings and custom values with the cloud backup (personal settings stay as they are).
    Returns a message for the Settings page."""
    if cloud.private():
        return "Private mode is on (Settings → Privacy), so the RoliTrade server isn't contacted. Turn it off to restore."
    try:
        found = cloud.Cloud().load_config()
    except (requests.RequestException, ValueError, KeyError):
        return "Couldn't reach the RoliTrade server. Check your internet connection and try again."
    if not found:
        return "There's no cloud backup for this PC yet. Saving your settings makes one."
    try:
        body = json.loads(found[0])
        text = body["config"]
    except (ValueError, KeyError, TypeError):
        return "The cloud backup couldn't be read, so nothing was changed."
    try:
        n = config.import_text(text, check=engine.Rules)
    except (ValueError, KeyError) as e:
        return f"The cloud backup wasn't restored, so nothing was changed: {e}"
    custom = body.get("custom_values")
    custom = {str(a): v for a, v in (custom if isinstance(custom, dict) else {}).items()
              if isinstance(v, int) and not isinstance(v, bool) and v > 0}
    for aid in set(rolimons.custom_values()) - set(custom):
        rolimons.set_custom_value(aid, None)
    for aid, value in custom.items():
        rolimons.set_custom_value(aid, value)
    _update(config_at=found[1], config_error=None)
    when = time.strftime("%d %b %Y %H:%M", time.localtime(found[1]))
    return f"Restored {n} settings and {len(custom)} custom value(s) from your backup of {when}."


# ---- trade history ----

def push_history(activity):
    """Upload completed trades not uploaded yet (all of them the first time). Safe to call from any thread."""
    if cloud.private():
        return
    with _history_lock:
        pushed = state().get("history_pushed", -1)
        with activity.lock:
            todo = [r for r in activity.data if r["type"] == "completed" and r["ts"] > pushed]
        try:
            for i in range(0, len(todo), HISTORY_CHUNK):
                part = todo[i:i + HISTORY_CHUNK]
                cloud.Cloud().add_history({r["trade_id"]: json.dumps(r) for r in part})
                _update(history_pushed=max(r["ts"] for r in part))
        except (requests.RequestException, ValueError, KeyError) as e:
            log.warning(f"Trade history backup: couldn't reach the RoliTrade server ({e.__class__.__name__}); "
                        f"it's tried again after the next completed trade.")


def pull_history(activity):
    """Add completed trades stored on the server that this PC doesn't have. Returns how many were added."""
    if cloud.private():
        return 0
    added = 0
    with _history_lock:
        seq = state().get("history_seq", 0)
        try:
            while True:
                rows, more = cloud.Cloud().history(seq)
                recs = []
                for s, text in rows:
                    seq = max(seq, s)
                    try:
                        rec = json.loads(text)
                    except ValueError:
                        continue
                    if _is_trade(rec):
                        recs.append(rec)
                added += _merge(activity, recs)
                _update(history_seq=seq)
                if not more:
                    break
        except (requests.RequestException, ValueError, KeyError) as e:
            log.warning(f"Trade history: couldn't get your backed-up trades ({e.__class__.__name__}); "
                        f"tried again next start.")
    if added:
        log.info(f"Trade history: added {added} completed trade(s) from your backup.")
    return added


def _is_trade(rec):
    """Whether a record from the server has the shape of a completed trade (anything else is skipped)."""
    num, opt = (int, float), (int, float, type(None))

    def item(x):  # as bot._side writes them; a page would fail on anything else
        return (isinstance(x, dict) and isinstance(x.get("name"), str) and isinstance(x.get("asset_id"), (str, int))
                and all(isinstance(x.get(k), opt) and not isinstance(x.get(k), bool) for k in ("worth", "rap", "value")))

    return (isinstance(rec, dict) and rec.get("type") == "completed" and isinstance(rec.get("ts"), num)
            and isinstance(rec.get("account_id"), (str, int))
            and all(isinstance(rec.get(k), str) for k in ("trade_id", "partner_id", "partner_name", "account"))
            and all(isinstance(rec.get(k), num) for k in ("give_worth", "get_worth"))
            and all(isinstance(rec.get(k, 0), num) for k in ("give_robux", "get_robux"))
            and rec.get("kind") in (None, "upgrade", "downgrade") and isinstance(rec.get("gain_pct"), opt)
            and isinstance(rec.get("notes", []), list)
            and all(isinstance(rec.get(k), list) and all(item(x) for x in rec[k]) for k in ("give", "get")))


def _merge(activity, recs):
    """Put completed trades this PC doesn't have into the activity list, in time order."""
    with activity.lock:
        have = {(str(r["account_id"]), r["trade_id"]) for r in activity.data if r["type"] == "completed"}
        new = [r for r in recs if (str(r.get("account_id")), r.get("trade_id")) not in have]
        if new:
            activity.data = sorted(activity.data + new, key=lambda r: r["ts"])
            activity.save()
    return len(new)


def sync_at_start(activity):
    """On start (in the background): back up any trades not uploaded yet, then fetch ones this PC is missing."""
    if cloud.private():
        return
    push_history(activity)
    pull_history(activity)
