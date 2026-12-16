"""Assemble the desktop files after installing the Windows runtime and dependencies."""
import re
import shutil
from pathlib import Path

bundle = Path("bundle")
for name in ("app.py", "retrieval.py", "providers.py", "LICENSE", "windows/launch.py"):
    shutil.copy(name, bundle)
assets = bundle / "assets"
assets.mkdir(exist_ok=True)
packages = Path("vendor/node_modules")
for package, files in {
    "katex": ["dist/katex.min.js", "dist/katex.min.css"],
    "marked": ["marked.min.js"],
    "dompurify": ["dist/purify.min.js"],
}.items():
    for filename in files:
        shutil.copy(packages / package / filename, assets)
    shutil.copy(next((packages / package).glob("LICENSE*")), assets / (package + "-license.txt"))
shutil.copytree(packages / "katex/dist/fonts", assets / "fonts", dirs_exist_ok=True)
html = Path("index.html").read_text(encoding="utf-8")
html = re.sub(r'https://cdn\.jsdelivr\.net/[^"]+/', '/assets/', html)
(bundle / "index.html").write_text(html, encoding="utf-8")
(bundle / "runtime/python312._pth").write_text(
    "python312.zip\n.\n..\nLib/site-packages\nimport site\n", encoding="ascii"
)
