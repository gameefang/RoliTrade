"""Sign in with a browser: open Chrome (or Edge) in a throwaway profile on a login page (Roblox, or Rolimons or
RoUtility to connect trade ads), wait for you to log in, then read the site's login cookie over the browser's
DevTools protocol.

Your normal browser profile is never touched. The throwaway profile lives in a temp folder that is
deleted afterwards, and the DevTools port listens on 127.0.0.1 only while the window is open.
"""
import json
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time

import requests
import websocket

LOGIN_URL = "https://www.roblox.com/login"
TIMEOUT_SECONDS = 600
POLL_SECONDS = 1.5
BROWSER_ARGS = ["--no-first-run", "--no-default-browser-check", "--disable-sync", "--new-window"]


def find_browser():
    """Path to Chrome or Edge, or None."""
    local = os.environ.get("LOCALAPPDATA", "")
    for path in (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                 r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
                 os.path.join(local, r"Google\Chrome\Application\chrome.exe"),
                 r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                 r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"):
        if path and os.path.exists(path):
            return path
    return None


class _Failed(Exception):
    pass


class BrowserLogin:
    """One sign-in window at a time. on_cookie(cookie) -> (ok, message) checks and saves what was signed in to.
    state is 'idle', 'waiting', 'done' or 'failed'; message says what happened."""

    def __init__(self, on_cookie):
        self.on_cookie = on_cookie
        self.state, self.message = "idle", ""
        self._lock = threading.Lock()

    def start(self, url=LOGIN_URL, cookie=(".ROBLOSECURITY", "roblox.com"), what="Log in to Roblox", on_cookie=None):
        """Open the window on url and wait for the cookie (name, domain). on_cookie replaces the default handler
        for this sign-in only."""
        with self._lock:
            if self.state == "waiting":
                return "A sign-in window is already open. Finish there first."
            exe = find_browser()
            if not exe:
                return "Couldn't find Chrome or Edge on this PC. Paste it manually instead."
            self.state, self.message = "waiting", f"{what} in the window that just opened."
        handler = on_cookie or self.on_cookie
        threading.Thread(target=self._run, args=(exe, url, cookie, handler), daemon=True).start()
        return f"Opening a sign-in window. {what} there; it closes by itself when you're done."

    def _finish(self, state, message):
        with self._lock:
            self.state, self.message = state, message

    def _run(self, exe, url, cookie_spec, on_cookie):
        profile = tempfile.mkdtemp(prefix="rolitrade-login-")
        proc = ws = None
        try:
            port = _free_port()
            proc = subprocess.Popen([exe, f"--user-data-dir={profile}", f"--remote-debugging-port={port}",
                                     *BROWSER_ARGS, url])
            ws = _connect(port, proc)
            tried, tried_at, problem, deadline = None, 0.0, "", time.time() + TIMEOUT_SECONDS
            while time.time() < deadline:
                if proc.poll() is not None:
                    raise _Failed("The sign-in window was closed before you finished logging in." + problem)
                try:
                    cookie = _cookie(ws, *cookie_spec)
                except (websocket.WebSocketException, OSError):
                    raise _Failed("The sign-in window was closed before you finished logging in." + problem)
                # a login that couldn't be saved is tried again every 20 seconds (Roblox may just have been busy)
                if cookie and (cookie != tried or time.time() - tried_at > 20):
                    tried, tried_at = cookie, time.time()
                    ok, message = on_cookie(cookie)
                    if ok:
                        self._finish("done", message)
                        return
                    problem = f" (The login couldn't be saved: {message})"
                time.sleep(POLL_SECONDS)
            raise _Failed("Sign-in timed out after 10 minutes. Try again." + problem)
        except _Failed as e:
            self._finish("failed", str(e))
        except Exception as e:
            self._finish("failed", f"Browser sign-in failed: {e}")
        finally:
            _close(ws, proc)
            _remove(profile)


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _connect(port, proc):
    """WebSocket to the browser's DevTools endpoint, once it's up."""
    for _ in range(60):
        if proc.poll() is not None:
            raise _Failed("The browser closed right away. Close other windows of it opened by RoliTrade and try again.")
        try:
            info = requests.get(f"http://127.0.0.1:{port}/json/version", timeout=2).json()
            return websocket.create_connection(info["webSocketDebuggerUrl"], timeout=15, suppress_origin=True)
        except (requests.RequestException, ValueError, KeyError, websocket.WebSocketException, OSError):
            time.sleep(0.5)
    raise _Failed("Couldn't connect to the browser window.")


def _call(ws, method, params=None, _ids=iter(range(1, 1 << 30))):
    msg_id = next(_ids)
    ws.send(json.dumps({"id": msg_id, "method": method, "params": params or {}}))
    while True:
        reply = json.loads(ws.recv())
        if reply.get("id") == msg_id:
            return reply.get("result") or {}


def _cookie(ws, name, domain):
    """The value of the cookie `name` on `domain`; with name "*", every cookie on that domain as a Cookie header
    (for sites whose sign-in is more than one cookie, like RoUtility)."""
    cookies = _call(ws, "Storage.getCookies").get("cookies", [])
    if name == "*":
        found = [f"{c['name']}={c['value']}" for c in cookies
                 if c.get("domain", "").endswith(domain) and c.get("name") and c.get("value")]
        return "; ".join(sorted(found)) or None
    for c in cookies:
        if c.get("name") == name and c.get("domain", "").endswith(domain) and c.get("value"):
            return c["value"]
    return None


def _close(ws, proc):
    if ws is not None:
        try:
            ws.send(json.dumps({"id": 0, "method": "Browser.close"}))
            ws.close()
        except (websocket.WebSocketException, OSError):
            pass
    if proc is not None:
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()


def _remove(profile):
    """Delete the throwaway profile (it holds the session cookie). The browser can hold files a moment after exit."""
    for _ in range(10):
        shutil.rmtree(profile, ignore_errors=True)
        if not os.path.exists(profile):
            return
        time.sleep(1)
