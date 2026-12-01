"""Startet die Bibliothek-App ohne Konsolenfenster und oeffnet den Browser.

Laeuft der Server schon, wird nur der Browser geoeffnet.
Ausgaben landen in app.log.
"""
import os
import sys
import threading
import time
import urllib.request
import webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from config import HOST, PORT  # noqa: E402

URL = f"http://{HOST}:{PORT}"


def running():
    try:
        urllib.request.urlopen(URL + "/api/library", timeout=2)
        return True
    except OSError:
        return False


def open_when_ready():
    for _ in range(60):
        if running():
            webbrowser.open(URL)
            return
        time.sleep(0.5)


if running():
    webbrowser.open(URL)
    sys.exit()

os.chdir(HERE)
sys.path.insert(0, HERE)
log = open(os.path.join(HERE, "app.log"), "a", encoding="utf-8", buffering=1)
sys.stdout = sys.stderr = log

import uvicorn  # noqa: E402

from app import app  # noqa: E402

threading.Thread(target=open_when_ready, daemon=True).start()
uvicorn.run(app, host=HOST, port=PORT, log_config=None)
