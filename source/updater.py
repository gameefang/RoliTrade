"""Code updates without a new RoliTrade.exe: every few hours (and at start) the app asks the RoliTrade server for the
newest code package. A newer one that fits this exe is downloaded, checked against the signing key built into the exe
(launcher.verify) and saved in data/updates/; it's used from the next start. The Dashboard offers a restart.

Only the exe-built-in launcher decides what runs, so a package that fails the signature check is never saved or used."""
import hashlib
import os
import sys
import threading

import requests

import cloud
import config

CHECK_SECONDS = 6 * 3600

state = {"ready": None, "error": None}   # ready: version downloaded and used from the next start


def running_code_version():
    return config.VERSION


def _launcher():
    """The exe's launcher module (its verify() and paths), or None when running the .py files."""
    if not getattr(sys, "frozen", False):
        return None
    import launcher
    return launcher if launcher.PUBLIC_KEY != "REPLACED_BY_KEYGEN" else None


def check(log):
    """Download a newer code package if there is one. Returns its version when one is ready for the next start."""
    launcher = _launcher()
    if launcher is None:
        return None
    c = cloud.Cloud()
    manifest = c.update_manifest()
    if not manifest:
        return None
    version = manifest.get("version", "0")
    if launcher.version_tuple(version) <= launcher.version_tuple(running_code_version()):
        return None
    if launcher.version_tuple(manifest.get("min_exe", "0")) > launcher.version_tuple(launcher.EXE_VERSION):
        return None  # needs a newer exe: the Dashboard's download notice covers that
    if state["ready"] == version:
        return version
    data = c.update_file(manifest["file"])
    if hashlib.sha256(data).hexdigest() != manifest.get("sha256") or not launcher.verify(data, manifest.get("sig", "")):
        log.warning(f"Code update {version} failed its signature check and was thrown away.")
        state["error"] = "signature"
        return None
    info = launcher.package_info(data)
    if info.get("version") != version:
        return None
    os.makedirs(launcher.UPDATE_DIR, exist_ok=True)
    for path, blob in ((launcher.ZIP_PATH, data), (launcher.SIG_PATH, manifest["sig"].encode())):
        tmp = path + ".tmp"
        with open(tmp, "wb") as f:
            f.write(blob)
        os.replace(tmp, path)
    state["ready"] = version
    log.info(f"RoliTrade {version} downloaded. Restart RoliTrade to use it.")
    return version


def run(log, stop):
    """Background loop: check at start, then every CHECK_SECONDS."""
    while True:
        try:
            check(log)
        except (requests.RequestException, ValueError, KeyError, OSError) as e:
            log.info(f"Update check skipped ({e.__class__.__name__}).")
        if stop.wait(CHECK_SECONDS):
            return


def start(log):
    stop = threading.Event()
    threading.Thread(target=run, args=(log, stop), daemon=True).start()
    return stop
