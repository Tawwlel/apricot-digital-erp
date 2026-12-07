"""Desktop launcher: runs the API + the app on this computer and shows it in its OWN window
(Windows WebView2 through pywebview), not in Chrome. No console window is needed.

Used by SupplyChain.vbs (after setup-once.bat) and by the PyInstaller installer build.
Data lives in %LOCALAPPDATA%\\SupplyChain so upgrades never touch it.
"""
import os
import secrets
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

PORT = int(os.environ.get("SC_PORT", "8765"))
FROZEN = hasattr(sys, "_MEIPASS")


def base_dir() -> Path:
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))


def data_dir() -> Path:
    root = os.environ.get("SC_DATA_DIR") or os.path.join(os.environ.get("LOCALAPPDATA", str(Path.home())), "SupplyChain")
    p = Path(root)
    p.mkdir(parents=True, exist_ok=True)
    return p


def port_open() -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", PORT)) == 0


def wait_for_server(timeout: float = 40) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if port_open():
            return True
        time.sleep(0.3)
    return False


def show_window(url: str, d: Path) -> bool:
    """Open the app in a native window. Returns False if no native window is available."""
    if os.environ.get("SC_NO_GUI"):
        return False
    try:
        import webview
    except Exception:
        return False
    try:
        webview.create_window("SupplyChain", url, width=1360, height=860, min_size=(1000, 650))
        webview.start(private_mode=False, storage_path=str(d / "webview"))
        return True
    except Exception as e:  # WebView2 missing etc.
        print("Native window failed:", e)
        return False


def main() -> None:
    url = f"http://127.0.0.1:{PORT}"
    d = data_dir()
    if sys.stdout is None or sys.stderr is None:  # started without a console (pythonw / windowed exe)
        log = open(d / "supplychain.log", "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stderr = log

    if port_open():  # already running: just open another window onto it
        if not show_window(url, d):
            webbrowser.open(url)
        return

    env_file = d / ".env"
    if not env_file.exists():  # first run: a private signing key for this computer
        env_file.write_text(f"JWT_SECRET={secrets.token_urlsafe(48)}\n# Optional: CREW_LLM_MODEL=ollama/llama3.1\n", encoding="utf-8")
    from dotenv import load_dotenv
    load_dotenv(env_file)
    os.environ.setdefault("SQLITE_PATH", str(d / "supplychain.db"))
    os.environ.setdefault("SC_STATIC_DIR", str(base_dir() / "web") if FROZEN else str(base_dir().parent / "app" / "dist"))
    os.environ.setdefault("CORS_ORIGINS", url)

    import uvicorn
    from app.main import app

    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    if not wait_for_server():
        print("The server did not start. See the log above.")
        return
    print(f"SupplyChain is running at {url}")
    if os.environ.get("SC_NO_GUI") or not show_window(url, d):
        if not os.environ.get("SC_NO_BROWSER"):
            webbrowser.open(url)
        t.join()  # no native window: keep serving until the process is stopped
    server.should_exit = True  # window closed: stop the server too
    t.join(timeout=5)


if __name__ == "__main__":
    main()
