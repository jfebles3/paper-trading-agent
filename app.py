"""Opens the trading terminal in its own window, like a desktop app: no browser, tabs or address bar.

start.bat runs this. It starts the terminal (Streamlit) in the background on this PC only, shows it in a
window drawn by Microsoft Edge WebView2 (built into Windows 10 and 11), and stops it when you close the window.
"""
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import webview

ROOT = Path(__file__).parent
TITLE = "Paper Trading Terminal"


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_until_ready(url, server, timeout=90):
    """True once the terminal answers, False if it stopped or took too long."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and server.poll() is None:
        try:
            with urllib.request.urlopen(f"{url}/_stcore/health", timeout=2) as r:
                if r.status == 200:
                    return True
        except OSError:
            time.sleep(0.5)
    return False


def main():
    port = free_port()
    url = f"http://127.0.0.1:{port}"
    log = open(ROOT / "logs" / "terminal.log", "w", encoding="utf-8")  # the server's output, for when it won't start
    server = subprocess.Popen(
        [sys.executable, "-m", "streamlit", "run", str(ROOT / "terminal.py"), "--server.headless", "true",
         "--server.address", "127.0.0.1", "--server.port", str(port), "--browser.gatherUsageStats", "false",
         "--client.toolbarMode", "viewer"],  # hides Streamlit's developer menu (Deploy, Rerun...)
        cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        if wait_until_ready(url, server):
            webview.create_window(TITLE, url, width=1440, height=920, min_size=(1000, 700))
        else:
            webview.create_window(TITLE, html="<body style='font-family:sans-serif;padding:2em'><h2>The terminal "
                                  "didn't start.</h2><p>Details are in <code>logs\\terminal.log</code>. Close this "
                                  "window and double-click start.bat again.</p></body>", width=640, height=300)
        if sys.platform == "win32":  # group under our own taskbar icon, not Python's
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("PaperTradingTerminal")
        webview.start(icon=str(ROOT / "assets" / "icon.ico"))
    finally:
        server.terminate()
        log.close()


if __name__ == "__main__":
    (ROOT / "logs").mkdir(exist_ok=True)
    main()
