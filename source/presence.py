"""Discord Rich Presence: while RoliTrade is open, your Discord profile shows that you're using it, what the bot is
doing in a few words, and how many trades it sent in the last 24 hours.

Only the fixed phrases in this file and that one number are ever shown: nothing about your Roblox accounts, your
items, values or who you trade with. It's handed to the Discord app running on this PC over its local pipe (no
sign-in, no webhook, nothing over the network from RoliTrade), and Discord shows it to whoever can see your profile.
It's off until you turn it on: RoliTrade asks once (the popup in app.py), and the switch is under Settings → Discord.
Nothing is shown while Discord isn't running either."""
import ctypes
import json
import msvcrt
import os
import struct
import threading
import time

from config import Settings

# The RoliTrade application's id from discord.com/developers/applications. The application's name and icon are
# what Discord shows ("Playing RoliTrade"). Not a secret. While blank, Rich Presence is off for everyone.
CLIENT_ID = "1582270850315321406"
KEY = ("Discord presence", "show rich presence")  # the setting
UPDATE_SECONDS = 15  # Discord takes at most 5 updates per 20 seconds
ANSWER_SECONDS = 10  # how long Discord gets to answer before the pipe is dropped and opened afresh
HANDSHAKE, FRAME = 0, 1  # the pipe's message kinds; anything else from Discord (2 = close) is a refusal


def enabled():
    """Whether the setting is on. Read each time, so a change applies at once; an unreadable settings file counts as off."""
    st = Settings()
    return st.broken is None and st.bool(*KEY)


def activity(bot, since):
    """What Discord shows: one of five phrases, the trades sent in the last 24 hours, and how long RoliTrade has been open."""
    doing = set(bot.doing.values()) if bot.running else None
    if doing is None:
        details = "Idle"
    elif bot.sandbox:
        details = "Testing in sandbox mode"
    elif "sending" in doing:
        details = "Sending trades"
    elif "finding" in doing:
        details = "Looking for traders"
    else:
        details = "Checking inbounds"
    sent = bot.counts_last_day()["sent"]
    return {"details": details, "state": f"{sent:,} trade{'' if sent == 1 else 's'} sent today",
            "timestamps": {"start": since}}


def _write(pipe, op, data):
    body = json.dumps(data).encode()
    pipe.write(struct.pack("<II", op, len(body)) + body)


def _read(pipe):
    """Discord's next message as (kind, data). OSError if it doesn't come within ANSWER_SECONDS: a plain read
    would wait for ever on a Discord that never answers, and the presence would be gone until RoliTrade restarts."""
    handle, waiting, deadline = msvcrt.get_osfhandle(pipe.fileno()), ctypes.c_ulong(), time.time() + ANSWER_SECONDS

    def exactly(n):
        while True:
            if not ctypes.windll.kernel32.PeekNamedPipe(ctypes.c_void_p(handle), None, 0, None, ctypes.byref(waiting), None):
                raise OSError("Discord closed the pipe")
            if waiting.value >= n:
                return pipe.read(n)
            if time.time() > deadline:
                raise OSError("Discord didn't answer")
            time.sleep(0.05)

    op, size = struct.unpack("<II", exactly(8))
    return op, json.loads(exactly(size))


def _connect(client_id):
    """A pipe to the Discord app on this PC that has accepted client_id, or None (Discord isn't running, or refused)."""
    for n in range(10):  # Discord listens on the first free one of these
        try:
            pipe = open(rf"\\.\pipe\discord-ipc-{n}", "r+b", buffering=0)
        except OSError:
            continue
        try:
            _write(pipe, HANDSHAKE, {"v": 1, "client_id": client_id})
            if _read(pipe)[0] == FRAME:
                return pipe
        except (OSError, ValueError):
            pass
        pipe.close()
    return None


def _show(pipe, what):
    _write(pipe, FRAME, {"cmd": "SET_ACTIVITY", "args": {"pid": os.getpid(), "activity": what},
                         "nonce": str(time.time_ns())})
    _read(pipe)


def start(bot, log):
    """Keep the presence current in the background for as long as RoliTrade runs. It's sent again every
    UPDATE_SECONDS even when unchanged: that's how a closed or restarted Discord is noticed."""
    if not CLIENT_ID:
        return

    def run():
        pipe, since = None, int(time.time())
        while True:
            try:
                if not enabled():
                    if pipe:
                        pipe.close()  # Discord takes the presence down when the pipe closes
                        pipe = None
                else:
                    if pipe is None:
                        pipe = _connect(CLIENT_ID)
                        if pipe:
                            log.info("Showing RoliTrade on your Discord profile (turn it off under Settings → Discord).")
                    if pipe:
                        _show(pipe, activity(bot, since))
            except (OSError, ValueError):  # Discord closed: look for it again next time round
                try:
                    if pipe:
                        pipe.close()
                except OSError:
                    pass
                pipe = None
            time.sleep(UPDATE_SECONDS)

    threading.Thread(target=run, daemon=True).start()
