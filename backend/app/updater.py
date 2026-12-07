"""Automatic updates. Downloads a signed update package from the publisher's website and stages it;
the launcher starts the new version on the next restart. Nothing about the client is uploaded:
this only ever performs a plain GET of a small version.json and, if newer, the update zip.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import threading
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

from . import keys
from .licensing import data_dir
from .version import LAUNCHER_API, VERSION

STATE: dict = dict(last_check=None, available=None, ready=False, message="", needs_installer=None)
_lock = threading.Lock()


def vt(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v)[:4])


def update_url() -> str:
    return os.environ.get("SC_UPDATE_URL", "").strip()


def verify_manifest(m: dict) -> None:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    pub = Ed25519PublicKey.from_public_bytes(base64.b64decode(keys.UPDATE_PUBLIC_B64))
    msg = f"{m['version']}|{m['sha256']}|{m.get('min_launcher', 1)}".encode()
    try:
        pub.verify(base64.b64decode(m["signature"]), msg)
    except (InvalidSignature, KeyError, ValueError):
        raise ValueError("update signature is not valid") from None


def _get(url: str, limit: int = 60_000_000) -> bytes:
    if not url.lower().startswith(("https://", "http://localhost", "http://127.0.0.1", "file://")):
        raise ValueError("updates must come from an https address")
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": f"ApricotOne/{VERSION}"}), timeout=15) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise ValueError("update file is too large")
    return data


def _safe_extract(zf: zipfile.ZipFile, dest: Path) -> None:
    root = dest.resolve()
    for n in zf.namelist():
        t = (dest / n).resolve()
        if root != t and root not in t.parents:
            raise ValueError("unsafe path in update package")
    zf.extractall(dest)


def check_and_stage(url: str | None = None, force: bool = False) -> dict:
    """Fetch version.json; if newer and genuine, download + stage it. Never raises.
    The publisher can hold updates back (for one client or everyone); `force` is the publisher asking for a check now."""
    url = url or update_url()
    if not force:
        try:
            from . import controls
            if controls.current().get("updates_paused"):
                STATE["message"] = "Updates are on hold. Your provider will release them shortly."
                return dict(STATE)
        except Exception:
            pass
    with _lock:
        STATE["last_check"] = time.strftime("%Y-%m-%d %H:%M")
    if not url:
        STATE["message"] = "Automatic updates are not configured."
        return dict(STATE)
    try:
        m = json.loads(_get(url))
        verify_manifest(m)
        if vt(m["version"]) <= vt(VERSION):
            STATE.update(available=None, ready=False, message="You have the latest version.", needs_installer=None)
            return dict(STATE)
        if int(m.get("min_launcher", 1)) > LAUNCHER_API:
            STATE.update(available=m["version"], ready=False, needs_installer=m.get("installer_url") or True,
                         message=f"Version {m['version']} needs a new installer. Download it from your provider.")
            return dict(STATE)
        updates = data_dir() / "updates"
        target = updates / m["version"]
        if not (target / "backend" / "app" / "main.py").exists():
            blob = _get(urllib.parse.urljoin(url, m["zip"]))
            if hashlib.sha256(blob).hexdigest() != m["sha256"]:
                raise ValueError("downloaded update is corrupt")
            tmp = updates / f"_tmp_{m['version']}"
            shutil.rmtree(tmp, ignore_errors=True)
            tmp.mkdir(parents=True)
            zp = tmp / "u.zip"
            zp.write_bytes(blob)
            with zipfile.ZipFile(zp) as zf:
                _safe_extract(zf, tmp / "x")
            zp.unlink()
            shutil.rmtree(target, ignore_errors=True)
            (tmp / "x").rename(target)
            shutil.rmtree(tmp, ignore_errors=True)
        (updates / "current.txt").write_text(m["version"], encoding="utf-8")
        for old in sorted((p for p in updates.iterdir() if p.is_dir() and p.name[0].isdigit()), key=lambda p: vt(p.name))[:-2]:
            shutil.rmtree(old, ignore_errors=True)  # keep the two newest
        STATE.update(available=m["version"], ready=True, needs_installer=None,
                     message=f"Version {m['version']} is ready. Restart the app to use it.")
    except Exception as e:  # offline, bad signature, etc.: never bother the user
        STATE["message"] = f"Update check skipped ({type(e).__name__})."
    return dict(STATE)


def start_background(interval_hours: float = 6) -> None:
    def loop():
        time.sleep(5)
        while True:
            check_and_stage()
            time.sleep(interval_hours * 3600)
    threading.Thread(target=loop, daemon=True).start()
