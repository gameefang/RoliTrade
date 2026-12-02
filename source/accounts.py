"""Roblox accounts. Cookies are encrypted with Windows DPAPI (only your Windows user can decrypt them)."""
import base64
import ctypes
import ctypes.wintypes as wt
import functools
import os
import threading

from config import DATA_DIR, load_json, save_json

ACCOUNTS_PATH = os.path.join(DATA_DIR, "accounts.json")
_lock = threading.RLock()


def _locked(fn):
    """One change to accounts.json at a time: the UI's threads and a browser sign-in can both be saving, and two
    read-change-write passes at once would lose one of the changes."""
    @functools.wraps(fn)
    def run(*args, **kwargs):
        with _lock:
            return fn(*args, **kwargs)
    return run


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _blob(data: bytes):
    buf = ctypes.create_string_buffer(data, len(data))
    return _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf


def _crypt(fn, data: bytes) -> bytes:
    src, _keep = _blob(data)
    dst = _Blob()
    if not fn(ctypes.byref(src), None, None, None, None, 0, ctypes.byref(dst)):
        raise OSError("Windows could not encrypt/decrypt the stored cookie (DPAPI error).")
    try:
        return ctypes.string_at(dst.pbData, dst.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(dst.pbData)


def protect(text: str) -> str:
    return base64.b64encode(_crypt(ctypes.windll.crypt32.CryptProtectData, text.encode())).decode()


def unprotect(token: str) -> str:
    return _crypt(ctypes.windll.crypt32.CryptUnprotectData, base64.b64decode(token)).decode()


def load():
    """[{user_id, name, enabled, cookie_enc, secret_enc?, roli_enc?}]"""
    return load_json(ACCOUNTS_PATH, [])


def save(accounts):
    save_json(ACCOUNTS_PATH, accounts, indent=1)


@_locked
def upsert(user_id, name, cookie):
    """Add an account or replace its cookie, keeping its enabled state, 2-step secret and Rolimons verification."""
    current = load()
    old = next((a for a in current if a["user_id"] == user_id), {})
    accounts = [a for a in current if a["user_id"] != user_id]
    accounts.append({**old, "user_id": user_id, "name": name, "enabled": old.get("enabled", True),
                     "cookie_enc": protect(cookie)})
    save(accounts)


@_locked
def set_enabled(user_id, enabled):
    accounts = load()
    for a in accounts:
        if a["user_id"] == user_id:
            a["enabled"] = enabled
    save(accounts)


@_locked
def remove(user_id):
    save([a for a in load() if a["user_id"] != user_id])


def cookie_of(account):
    return unprotect(account["cookie_enc"])


@_locked
def set_secret(user_id, secret):
    """Store (encrypted) or clear (None) the account's authenticator secret."""
    accounts = load()
    for a in accounts:
        if a["user_id"] == user_id:
            if secret:
                a["secret_enc"] = protect(secret)
            else:
                a.pop("secret_enc", None)
    save(accounts)


@_locked
def set_roli(user_id, token):
    """Store (encrypted) or clear (None) the account's Rolimons _RoliVerification, used to post trade ads."""
    accounts = load()
    for a in accounts:
        if a["user_id"] == user_id:
            if token:
                a["roli_enc"] = protect(token)
            else:
                a.pop("roli_enc", None)
    save(accounts)


def roli_of(account):
    """The account's Rolimons verification, or None."""
    return unprotect(account["roli_enc"]) if account.get("roli_enc") else None


@_locked
def set_routility(user_id, cookies):
    """Store (encrypted) or clear (None) the account's RoUtility sign-in cookies, used to post trade ads there."""
    accounts = load()
    for a in accounts:
        if a["user_id"] == user_id:
            if cookies:
                a["routility_enc"] = protect(cookies)
            else:
                a.pop("routility_enc", None)
    save(accounts)


def routility_of(account):
    """The account's RoUtility sign-in cookies (a Cookie header), or None."""
    return unprotect(account["routility_enc"]) if account.get("routility_enc") else None


def secret_of(account):
    """The account's authenticator secret, or None."""
    return unprotect(account["secret_enc"]) if account.get("secret_enc") else None
