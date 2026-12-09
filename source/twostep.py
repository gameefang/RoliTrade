"""Roblox 2-step verification codes: generated from your authenticator secret, or typed on the dashboard."""
import base64
import hmac
import struct
import threading
import time
from email.utils import parsedate_to_datetime

PROMPT_TIMEOUT_SECONDS = 600
EDGE_SECONDS = 5  # a PC clock a few seconds off Roblox's still lands in the same 30-second step away from its edges


def normalize_secret(secret):
    """Upper-case base32 without spaces/dashes. ValueError if it isn't a usable authenticator secret."""
    s = "".join(secret.split()).replace("-", "").upper().rstrip("=")
    try:
        base64.b32decode(s + "=" * (-len(s) % 8))
    except (ValueError, base64.binascii.Error):
        raise ValueError("That isn't an authenticator secret (it should be letters A-Z and digits 2-7).")
    if len(s) < 16:
        raise ValueError("That secret is too short. Use the setup key Roblox showed when you added the authenticator app.")
    return s


_skew = 0.0  # seconds Roblox's clock is ahead of this PC's; codes are made on Roblox's time, not the PC's


def saw_server_date(header):
    """Note Roblox's clock from a response's Date header, so a PC clock that is minutes off still makes valid codes."""
    global _skew
    try:
        _skew = parsedate_to_datetime(header).timestamp() - time.time()
    except (TypeError, ValueError):
        pass


def now():
    return time.time() + _skew


def totp(secret, at=None):
    """The current 6-digit authenticator code (RFC 6238: SHA-1, 30-second steps)."""
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    counter = int((now() if at is None else at) // 30)
    digest = hmac.new(key, struct.pack(">Q", counter), "sha1").digest()
    offset = digest[-1] & 0x0F
    return f"{(struct.unpack('>I', digest[offset:offset + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


class AuthenticatorCodes:
    """Codes from saved secrets, one per account at a time. Waits (at most ~40 s) so a code is never made near
    its 30-second step's edge, where a PC clock ahead of Roblox's sends a code Roblox doesn't accept yet, and
    never reuses a step already answered (both of an account's threads share it)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._last_step = {}  # account name -> step of the last code handed out

    def code(self, name, secret):
        with self._lock:
            t = now()
            step, last = int(t // 30), self._last_step.get(name, -1)
            if step <= last or t % 30 > 30 - EDGE_SECONDS:
                step = max(step, last) + 1
            at = max(t, step * 30 + EDGE_SECONDS)
            time.sleep(at - t)
            self._last_step[name] = step
            return totp(secret, at)


class CodePrompts:
    """Codes the bot is waiting for you to type in, one per account. Both of an account's threads share it."""

    def __init__(self):
        self._lock = threading.Lock()
        self._pending = {}  # account name -> {"media": str, "event": Event, "code": str|None}

    def pending(self):
        with self._lock:
            return {name: p["media"] for name, p in self._pending.items()}

    def ask(self, name, media, stop_event):
        """Block until a code for this account is submitted (or stop / timeout). Returns it or None."""
        with self._lock:
            p = self._pending.get(name)
            if p is None:
                p = self._pending[name] = {"media": media, "event": threading.Event(), "code": None}
        deadline = time.time() + PROMPT_TIMEOUT_SECONDS
        while not p["event"].wait(1):
            if stop_event.is_set() or time.time() > deadline:
                break
        with self._lock:
            if self._pending.get(name) is p:
                del self._pending[name]
        return p["code"]

    def submit(self, name, code):
        code = "".join(ch for ch in code if ch.isdigit())
        with self._lock:
            p = self._pending.get(name)
            if p is None:
                return "Nothing is waiting for a code on that account."
            if len(code) not in (6, 8):
                return "Enter the 6-digit code."
            p["code"] = code
            p["event"].set()
        return f"Code sent for {name}."
