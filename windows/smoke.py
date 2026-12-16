"""Exercise the installed app over HTTP on the Windows build machine."""
import json
import os
import time
from pathlib import Path
from urllib.request import Request, urlopen

base = "http://127.0.0.1:18761"
for attempt in range(90):
    try:
        with urlopen(base, timeout=2) as response:
            assert b"findPassage" in response.read()
        break
    except OSError:
        time.sleep(1)
else:
    raise RuntimeError("Installed application did not start")

def post(path, body, content_type="application/json"):
    request = Request(base + path, data=body, headers={"Content-Type": content_type})
    with urlopen(request, timeout=600) as response:
        return json.load(response)

nid = post("/api/notebooks", b'{"name":"Installer test"}')["id"]
prefix = f"/api/notebooks/{nid}"
text = b"The calibration report records a baseline measurement of thermal expansion. " * 12
upload = (b'--sample\r\nContent-Disposition: form-data; name="file"; filename="report.txt"\r\n'
          b'Content-Type: text/plain\r\n\r\n' + text + b'\r\n--sample--\r\n')
post(prefix + "/sources", upload, "multipart/form-data; boundary=sample")
assert post(prefix + "/passages", b'{"phrase":"thermal expansion"}')["hits"]
assert (Path(os.environ["LOCALAPPDATA"]) / "Local Notebook Preview/data/notebook.db").is_file()

for attempt in range(30):
    if (Path(os.environ["LOCALAPPDATA"]) / "Local Notebook Preview/ui-ready").exists():
        break
    time.sleep(1)
else:
    raise RuntimeError("The desktop window did not load")
