"""The RoliTrade server: hands out owner lists of the items you may ask for (read centrally, so the bot doesn't
spend its own Roblox calls on them), shares who has accepted RoliTrades' trades (Accept Radar) and traders' public
Rolimons info, and keeps a backup of your settings and completed trades. It's free to use and needs no account:
each copy of RoliTrade is told apart by a hash of this PC's Windows machine id."""
import hashlib
import winreg

import requests

from config import EXE_VERSION, SERVER_CA_PATH

SERVER = "https://162.35.39.34"
CHUNK = 500  # asset ids per owner-list request (the server takes up to 1,000)


def _hwid():
    """This PC's id: a hash of Windows' machine GUID (stays the same across restarts and RoliTrade updates)."""
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography",
                        0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
        guid = winreg.QueryValueEx(k, "MachineGuid")[0]
    return hashlib.sha256(f"tradebot:{guid}".encode()).hexdigest()[:32]


def newer_release():
    """{"version", "download", "notes"} if the server knows a RoliTrade.exe newer than this one (a full download,
    for changes code updates can't carry), else None. Network trouble counts as nothing newer."""
    try:
        r = requests.get(SERVER + "/version", verify=SERVER_CA_PATH, timeout=15)
        release = r.json() if r.ok else {}
        newest = tuple(int(x) for x in str(release.get("version", "0")).split("."))
    except (requests.RequestException, ValueError):
        return None
    return release if newest > tuple(int(x) for x in EXE_VERSION.split(".")) else None


class Cloud:
    def __init__(self):
        self.headers = {"X-Hwid": _hwid()}

    def _post(self, path, body, timeout=30):
        r = requests.post(SERVER + path, json=body, headers=self.headers, verify=SERVER_CA_PATH, timeout=timeout)
        r.raise_for_status()
        return r.json()

    def accepters(self, report=()):
        """Report people who accepted a trade this PC's bots sent, and get everyone who accepted any RoliTrade's
        trade lately: [user id], most recent first."""
        return self._post("/accepters", {"report": [str(u) for u in report]})["accepters"]

    def save_config(self, body):
        """Back up the settings (JSON text). Returns when the server saved them."""
        return self._post("/config/save", {"body": body})["at"]

    def load_config(self):
        """(settings backup JSON text, when saved), or None if nothing is backed up."""
        r = self._post("/config/load", {})
        return (r["body"], r["at"]) if r else None

    def add_history(self, trades):
        """Back up completed trades: {trade id: record JSON text}."""
        self._post("/history/add", {"trades": trades}, timeout=60)

    def history(self, after):
        """([(seq, record JSON text)] stored after seq, oldest first; whether more follow)."""
        r = self._post("/history", {"after": after}, timeout=60)
        return [tuple(t) for t in r["trades"]], r["more"]

    def players(self, ids, report=None):
        """{user id: shared Rolimons info with "at"} for the traders the server knows (looked up by the server or
        any RoliTrade lately), reporting the lookups this bot just made on the way: {user id: info}."""
        return self._post("/players", {"ids": [str(u) for u in ids], "report": report or {}}, timeout=60)["players"]

    def _get(self, path, timeout=60):
        r = requests.get(SERVER + path, headers=self.headers, verify=SERVER_CA_PATH, timeout=timeout)
        r.raise_for_status()
        return r

    def update_manifest(self):
        """The newest code update: {"version", "min_exe", "file", "sha256", "sig", "notes"}, or {} if none."""
        return self._get("/update").json()

    def update_file(self, name):
        """A code update package's bytes."""
        return self._get("/update/" + name, timeout=120).content

    def owner_lists(self, known):
        """{asset id: {"at", "owners", "held"}} for the items whose list on the server is newer than `known[asset id]`."""
        ids, out = list(known), {}
        for i in range(0, len(ids), CHUNK):
            part = {a: known[a] for a in ids[i:i + CHUNK]}
            out.update(self._post("/owners", {"known": part}, timeout=120)["lists"])
        return out
