"""Windowed launcher. The server lives only for the lifetime of the desktop window."""
import ctypes
import os
import socket
import sys
import threading
import time
import traceback
from pathlib import Path

workspace = Path(os.environ["LOCALAPPDATA"]) / "Local Notebook Preview"
workspace.mkdir(exist_ok=True)
os.environ["LOCAL_NOTEBOOK_WORKSPACE"] = str(workspace)
os.environ["NOTEBOOK_DESKTOP"] = "1"


def main():
    import uvicorn
    import webview
    from app import app

    webview.settings["ALLOW_DOWNLOADS"] = True

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", int(os.getenv("NOTEBOOK_TEST_PORT", "0"))))
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_config=None, access_log=False))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            for _ in range(300):
                if server.started:
                    break
                if not thread.is_alive():
                    raise RuntimeError("The document service stopped during startup.")
                time.sleep(0.05)
            else:
                raise TimeoutError("The document service did not start.")
            window = webview.create_window("Local Notebook", f"http://127.0.0.1:{port}",
                                           width=1320, height=850, min_size=(960, 600))
            if os.getenv("NOTEBOOK_TEST_PORT"):
                def check_ui():
                    if window.evaluate_js("Boolean(document.getElementById('folderButton'))"):
                        (workspace / "ui-ready").touch()
                window.events.loaded += check_ui
            webview.start(gui="edgechromium", private_mode=False, storage_path=str(workspace / "WebView"),
                          icon=str(Path(__file__).with_name("book.ico")))
        finally:
            server.should_exit = True
            thread.join(timeout=10)


if __name__ == "__main__":
    with (workspace / "desktop.log").open("w", encoding="utf-8", buffering=1) as log:
        sys.stdout = sys.stderr = log
        try:
            main()
        except Exception as error:
            traceback.print_exc()
            ctypes.windll.user32.MessageBoxW(None, f"{error}\nSee {log.name}", "Local Notebook", 16)
            sys.exit(1)
