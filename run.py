"""Starts Local Notebook and opens it in the browser. Used by start.bat / start.sh."""
import os
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.chdir(Path(__file__).resolve().parent)

HOST = os.getenv("HOST", "127.0.0.1")


def busy(port):
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1" if HOST in ("0.0.0.0", "") else HOST, port)) == 0


def main():
    import uvicorn

    port = int(os.getenv("PORT", "8000"))
    for p in range(port, port + 20):  # if 8000 is taken (e.g. a copy is already running), use the next free port
        if not busy(p):
            port = p
            break
    url = f"http://127.0.0.1:{port}"

    def open_when_ready():
        for _ in range(120):
            if busy(port):
                webbrowser.open(url)
                return
            time.sleep(0.5)

    threading.Thread(target=open_when_ready, daemon=True).start()
    print(f"\nLocal Notebook is running at {url}\nKeep this window open while you use it. Close it (or press Ctrl+C) to stop.\n")
    from app import app

    uvicorn.run(app, host=HOST, port=port, log_level="warning")


if __name__ == "__main__":
    main()
