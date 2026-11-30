"""RoliTrade.exe's entry point. It never changes between code updates: it's the part that decides which code runs.

Code updates (see updater.py) arrive as a zip of compiled modules plus an Ed25519 signature, saved in data/updates/.
On every start this checks the zip against PUBLIC_KEY (built into the exe, so nobody can swap in their own code),
puts it in front of the code built into the exe, and starts the app. If the update is missing, unsigned, needs a newer
exe, is no newer than the code built into this exe, or crashes while starting, RoliTrade runs the code built into the exe instead and won't try that update again.

The matching private key lives only on the developer's PC (tools/publish_update.py) and must never be shared."""
import base64
import json
import os
import subprocess
import sys
import time
import traceback
import zipfile

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

EXE_VERSION = "1.3.1"  # this exe's version; a code update may require a newer one ("min_exe")
PUBLIC_KEY = "D9vRvvaEv13MSpGgj2danYsCzbA9ajc+Bjy88MNzu+A="  # base64 of the raw 32-byte Ed25519 public key that signs code updates
STARTUP_GRACE_SECONDS = 60          # an update that crashes RoliTrade within this long after starting is set aside


def _root():
    """The folder holding config.cfg, data/ and logs/: next to RoliTrade.exe, or above source/ when run as .py."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


UPDATE_DIR = os.path.join(_root(), "data", "updates")
ZIP_PATH = os.path.join(UPDATE_DIR, "code.zip")
SIG_PATH = os.path.join(UPDATE_DIR, "code.sig")
STATE_PATH = os.path.join(UPDATE_DIR, "state.json")  # {"bad": [code versions that failed to start]}


def version_tuple(v):
    try:
        return tuple(int(x) for x in str(v).split("."))
    except ValueError:
        return (0,)


def verify(data, sig_b64):
    """Whether these bytes were signed with the update key."""
    try:
        Ed25519PublicKey.from_public_bytes(base64.b64decode(PUBLIC_KEY)).verify(base64.b64decode(sig_b64), data)
        return True
    except (InvalidSignature, ValueError):
        return False


def package_info(data):
    """The manifest inside a code zip: {"version", "min_exe"}."""
    import io
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return json.loads(z.read("manifest.json"))


def _state():
    try:
        with open(STATE_PATH, encoding="utf8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def mark_bad(version, why):
    st = _state()
    st["bad"] = sorted(set(st.get("bad", [])) | {version})
    st["last_error"] = why[-4000:]
    os.makedirs(UPDATE_DIR, exist_ok=True)
    with open(STATE_PATH, "w", encoding="utf8") as f:
        json.dump(st, f)


def _built_in_version():
    """The version of the code built into this exe (config.VERSION), read without keeping config loaded: the app
    imports it afresh, from the update when one is used."""
    import config
    version = config.VERSION
    del sys.modules["config"]
    return version


def usable_update():
    """(code version, zip path) of a downloaded update that's signed, fits this exe, is newer than the code built
    into it and hasn't failed before; else None."""
    if not (os.path.exists(ZIP_PATH) and os.path.exists(SIG_PATH)):
        return None
    try:
        with open(ZIP_PATH, "rb") as f:
            data = f.read()
        with open(SIG_PATH, encoding="utf8") as f:
            sig = f.read().strip()
        if not verify(data, sig):
            return None
        info = package_info(data)
    except (OSError, ValueError, KeyError, zipfile.BadZipFile):
        return None
    if version_tuple(info.get("min_exe", "0")) > version_tuple(EXE_VERSION):
        return None
    if info.get("version") in _state().get("bad", []):
        return None
    if version_tuple(info.get("version", "0")) <= version_tuple(_built_in_version()):
        return None  # left over from before a newer RoliTrade.exe was installed
    return info["version"], ZIP_PATH


def _drop_update(zip_path):
    """Forget everything imported from the update so the built-in code can load cleanly."""
    if zip_path in sys.path:
        sys.path.remove(zip_path)
    for name, mod in list(sys.modules.items()):
        if (getattr(mod, "__file__", "") or "").startswith(zip_path):
            del sys.modules[name]
    os.environ.pop("ROLITRADE_CODE_ZIP", None)


def main():
    os.environ["ROLITRADE_EXE_VERSION"] = EXE_VERSION
    os.environ.pop("ROLITRADE_CODE_ZIP", None)  # a restarted copy inherits the old one's environment
    found = usable_update() if PUBLIC_KEY != "REPLACED_BY_KEYGEN" else None
    version = None
    if found:
        version, zip_path = found
        sys.path.insert(0, zip_path)
        os.environ["ROLITRADE_CODE_ZIP"] = zip_path
        try:
            import app  # noqa: F401  (the update's app module)
        except Exception:
            mark_bad(version, traceback.format_exc())
            _drop_update(zip_path)
            version = None
    import app
    started = time.time()
    try:
        app.main()
    except Exception:
        if version is None or time.time() - started > STARTUP_GRACE_SECONDS:
            raise
        # the update broke RoliTrade while starting: set it aside and start again on the built-in code
        mark_bad(version, traceback.format_exc())
        subprocess.Popen([sys.executable] if getattr(sys, "frozen", False) else [sys.executable, os.path.abspath(__file__)],
                         cwd=_root(), close_fds=True,
                         env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"})  # a fresh copy, not a child of this one
        raise


if __name__ == "__main__":
    main()
