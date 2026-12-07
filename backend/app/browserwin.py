"""One browser window, run as its own small program: python -m app.browserwin <url> <profile folder>.
A thin toolbar (back, forward, reload, address) is added to every page it shows."""
from __future__ import annotations

import sys
from pathlib import Path

TOOLBAR_JS = r"""
(function () {
  if (window.top !== window || document.getElementById('apricot-bar')) return;
  var host = document.createElement('div'); host.id = 'apricot-bar';
  host.style.cssText = 'position:fixed;top:0;left:0;right:0;height:40px;z-index:2147483647;';
  var root = host.attachShadow({ mode: 'closed' });
  root.innerHTML = '<style>*{box-sizing:border-box;font:13px Segoe UI,sans-serif}' +
    '.b{display:flex;gap:6px;align-items:center;height:40px;padding:5px 8px;background:#fff7f0;border-bottom:1px solid #f0d9c8}' +
    'button{border:0;border-radius:8px;background:#fff;box-shadow:inset 0 0 0 1px #e7d3c3;width:30px;height:28px;cursor:pointer;color:#5a3a22}' +
    'button:hover{background:#ffe9d6}input{flex:1;height:28px;border:0;border-radius:8px;padding:0 10px;box-shadow:inset 0 0 0 1px #e7d3c3;background:#fff;color:#2b1b10}' +
    '</style><div class="b"><button id="bk" title="Back">&#8592;</button><button id="fw" title="Forward">&#8594;</button>' +
    '<button id="rl" title="Reload">&#8635;</button><input id="ad" spellcheck="false"></div>';
  var $ = function (i) { return root.getElementById(i); };
  var call = function (m, a) { if (window.pywebview && window.pywebview.api) window.pywebview.api[m](a); };
  $('bk').onclick = function () { history.back(); }; $('fw').onclick = function () { history.forward(); };
  $('rl').onclick = function () { location.reload(); };
  $('ad').value = location.href;
  $('ad').onkeydown = function (e) { if (e.key === 'Enter') call('go', $('ad').value); };
  (document.body || document.documentElement).appendChild(host);
  var s = document.createElement('style'); s.textContent = 'html{margin-top:40px !important}'; document.head && document.head.appendChild(s);
})();
"""


class Api:
    def __init__(self) -> None:
        self.window = None

    def go(self, text: str) -> None:
        from .browser import BrowserError, normalize
        try:
            self.window.load_url(normalize(text))
        except BrowserError:
            pass


def main() -> int:
    import webview
    from .browser import BrowserError, normalize
    if len(sys.argv) < 3:
        return 2
    try:
        url = normalize(sys.argv[1])
    except BrowserError:
        return 2
    profile = Path(sys.argv[2]); profile.mkdir(parents=True, exist_ok=True)
    api = Api()
    try:
        webview.settings["ALLOW_DOWNLOADS"] = True
    except Exception:
        pass
    w = webview.create_window("Apricot One Browser", url, width=1200, height=800, min_size=(700, 500), js_api=api)
    api.window = w

    def on_loaded() -> None:
        try:
            w.evaluate_js(TOOLBAR_JS)
        except Exception:
            pass
    w.events.loaded += on_loaded
    webview.start(private_mode=False, storage_path=str(profile))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
