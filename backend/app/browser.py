"""Built-in web browser: opens sites in their own Apricot One window (WebView2, the same engine as Edge), so staff
can use supplier portals, bank sites and maps without leaving for another program. Sign-ins are kept in a
separate profile from the app itself. Bookmarks belong to each person.
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote_plus, urlparse

from .store import Store

SEARCH = "https://duckduckgo.com/?q="
MAX_BOOKMARKS = 60
MAX_WINDOWS = 6
_procs: list = []
_DOMAIN = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,}(?::\d{2,5})?(?:[/?#].*)?$", re.I)


class BrowserError(ValueError):
    pass


def _blocked_host(host: str) -> bool:
    """The browser must never become a way to reach this computer's own program or the office network."""
    h = host.strip("[]").lower()
    if not h or h == "localhost" or h.endswith((".localhost", ".local", ".internal", ".lan", ".home", ".test")):
        return True
    try:
        ip = ipaddress.ip_address(h)
        return ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified
    except ValueError:
        pass
    if re.fullmatch(r"[0-9.]+|0x[0-9a-f]+|[0-9]+", h):    # odd spellings of an IP address (2130706433, 0x7f000001)
        return True
    return "." not in h                                    # single-word names resolve on the local network


def normalize(text: str) -> str:
    """What the person typed -> a safe web address. Words become a web search."""
    t = (text or "").strip()
    if not t or len(t) > 2000:
        raise BrowserError("Type a website address or something to search for.")
    if re.match(r"^[a-z][a-z0-9+.-]*:", t, re.I) and not re.match(r"^https?://", t, re.I) and not re.match(r"^[^/\s]+:\d+", t):
        raise BrowserError("Only web addresses (http and https) can be opened here.")
    if re.match(r"^https?://", t, re.I):
        url = t
    elif _DOMAIN.match(t) or re.match(r"^\d{1,3}(\.\d{1,3}){3}(:\d+)?(/.*)?$", t):
        url = "https://" + t
    else:
        return SEARCH + quote_plus(t)
    p = urlparse(url)
    if not p.hostname or _blocked_host(p.hostname) or p.username or p.password:
        raise BrowserError("That address is not allowed. Only public websites can be opened.")
    return url


def open_window(url: str, data_dir: Path) -> None:
    if os.environ.get("SC_NO_GUI") or not sys.platform.startswith("win"):
        raise BrowserError("The built-in browser opens in the Apricot One program on Windows.")
    alive = [p for p in _procs if p.poll() is None]
    _procs[:] = alive
    if len(alive) >= MAX_WINDOWS:
        raise BrowserError(f"{MAX_WINDOWS} browser windows are already open. Close one first.")
    here = Path(__file__).resolve().parent.parent
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    env = dict(os.environ, PYTHONPATH=str(here))
    _procs.append(subprocess.Popen([sys.executable, "-m", "app.browserwin", url, str(data_dir / "browser")], cwd=str(here), env=env, creationflags=flags))


# The toolbar shown on top of a website when it is opened inside the main Apricot One window.
HERE_BAR_JS = r"""
(function () {
  var APP = __APP__, MARKS = __MARKS__;
  function blocked(h) {
    h = h.replace(/^\[|\]$/g, '').toLowerCase();
    if (!h || h === 'localhost' || /\.(localhost|local|internal|lan|home|test)$/.test(h)) return true;
    if (h.indexOf(':') >= 0) return true;
    var m = h.match(/^(\d+)\.(\d+)\.(\d+)\.(\d+)$/);
    if (m) { var a = +m[1], b = +m[2]; return a === 10 || a === 127 || a === 0 || a >= 224 || (a === 172 && b >= 16 && b <= 31) || (a === 192 && b === 168) || (a === 169 && b === 254) || (a === 100 && b >= 64 && b <= 127); }
    if (/^[0-9.]+$|^0x[0-9a-f]+$/.test(h)) return true;
    return h.indexOf('.') < 0;
  }
  function norm(t) {
    t = (t || '').trim(); if (!t) return null;
    var u;
    if (/^https?:\/\//i.test(t)) u = t;
    else if (/^[a-z0-9-]+(\.[a-z0-9-]+)+(:\d+)?([\/?#].*)?$/i.test(t)) u = 'https://' + t;
    else if (/^[a-z][a-z0-9+.-]*:/i.test(t) && !/^[^\/\s]+:\d+/.test(t)) return null;
    else return 'https://duckduckgo.com/?q=' + encodeURIComponent(t);
    try { var p = new URL(u); if (blocked(p.hostname) || p.username || p.password) return null; } catch (e) { return null; }
    return u;
  }
  function build() {
    if (window.top !== window || document.getElementById('apricot-bar')) return;
    var host = document.createElement('div'); host.id = 'apricot-bar';
    host.style.cssText = 'position:fixed;bottom:0;left:0;right:0;height:42px;z-index:2147483647;';
    var root = host.attachShadow({ mode: 'closed' });
    var st = document.createElement('style');
    st.textContent = '*{box-sizing:border-box;font:13px Segoe UI,sans-serif}.b{display:flex;gap:6px;align-items:center;height:42px;padding:5px 8px;background:#fff7f0;border-top:1px solid #f0d9c8}' +
      'button,select{border:0;border-radius:8px;background:#fff;box-shadow:inset 0 0 0 1px #e7d3c3;height:30px;cursor:pointer;color:#5a3a22}button{min-width:30px;padding:0 8px}button:hover{background:#ffe9d6}' +
      '.home{background:#c2410c;color:#fff;font-weight:600;box-shadow:none}.home:hover{background:#9a3412}input{flex:1;height:30px;border:0;border-radius:8px;padding:0 10px;box-shadow:inset 0 0 0 1px #e7d3c3;background:#fff;color:#2b1b10}select{max-width:140px}';
    root.appendChild(st);
    var bar = document.createElement('div'); bar.className = 'b'; root.appendChild(bar);
    function btn(label, title, fn, cls) { var b = document.createElement('button'); b.textContent = label; b.title = title; if (cls) b.className = cls; b.onclick = fn; bar.appendChild(b); return b; }
    btn('\u2190 Apricot One', 'Back to Apricot One', function () { location.href = APP; }, 'home');
    btn('\u2190', 'Back', function () { history.back(); }); btn('\u2192', 'Forward', function () { history.forward(); }); btn('\u21BB', 'Reload', function () { location.reload(); });
    var ad = document.createElement('input'); ad.spellcheck = false; ad.value = location.href; bar.appendChild(ad);
    ad.onkeydown = function (e) { if (e.key === 'Enter') { var u = norm(ad.value); if (u) location.href = u; else ad.style.boxShadow = 'inset 0 0 0 2px #dc2626'; } };
    if (MARKS.length) {
      var sel = document.createElement('select'); var o = document.createElement('option'); o.textContent = 'Bookmarks'; o.value = ''; sel.appendChild(o);
      MARKS.forEach(function (m) { var x = document.createElement('option'); x.textContent = m.title; x.value = m.url; sel.appendChild(x); });
      sel.onchange = function () { var u = norm(sel.value); if (u) location.href = u; }; bar.appendChild(sel);
    }
    (document.body || document.documentElement).appendChild(host);
    var s = document.createElement('style'); s.id = 'apricot-bar-pad'; s.textContent = 'html{margin-bottom:42px !important}'; (document.head || document.documentElement).appendChild(s);
  }
  build();
  if (!window.__apricotBarTimer) window.__apricotBarTimer = setInterval(build, 1000);    // pages that rebuild themselves cannot remove the way back
})();
"""

_here: dict = {}


def _gui_ok() -> bool:
    return not os.environ.get("SC_NO_GUI") and sys.platform.startswith("win")


def open_here(url: str, app_url: str, marks: list[dict]) -> None:
    """Show the website inside the main Apricot One window, with a toolbar whose first button returns to the app."""
    if not _gui_ok():
        raise BrowserError("The built-in browser opens in the Apricot One program on Windows.")
    import webview
    if not webview.windows:
        raise BrowserError("The Apricot One window is not available. Use 'Open in a separate window' instead.")
    w = webview.windows[0]
    host = urlparse(app_url).netloc
    _here["js"] = (HERE_BAR_JS.replace("__APP__", json.dumps(app_url)).replace("__MARKS__", json.dumps([dict(title=m["title"], url=m["url"]) for m in marks[:MAX_BOOKMARKS]])))
    if _here.get("window") is not w:
        _here["window"] = w

        def on_loaded() -> None:
            try:
                if urlparse(w.get_current_url() or "").netloc == host:
                    return                       # this is Apricot One itself: no toolbar on top of it
                w.evaluate_js(_here["js"])
            except Exception:
                pass
        w.events.loaded += on_loaded
    w.load_url(url)


def bookmarks(store: Store, user: dict) -> list[dict]:
    rows = store.select("browser_bookmarks", {"user_id": user["id"]})
    return sorted(rows, key=lambda r: (r.get("created_at") or ""))


def add_bookmark(store: Store, user: dict, title: str, url: str) -> dict:
    url = normalize(url)
    if url.startswith(SEARCH):
        raise BrowserError("Bookmarks need a website address.")
    rows = bookmarks(store, user)
    if any(r["url"] == url for r in rows):
        raise BrowserError("That site is already in your bookmarks.")
    if len(rows) >= MAX_BOOKMARKS:
        raise BrowserError(f"You can keep up to {MAX_BOOKMARKS} bookmarks. Remove one first.")
    host = urlparse(url).hostname or url
    return store.insert("browser_bookmarks", dict(business_id=user["business_id"], user_id=user["id"],
                                                  title=(title or host).strip()[:80] or host, url=url[:2000]))


def remove_bookmark(store: Store, user: dict, bid: str) -> None:
    row = store.get("browser_bookmarks", bid)
    if not row or row["user_id"] != user["id"]:
        raise BrowserError("Bookmark not found.")
    store.delete("browser_bookmarks", bid)
